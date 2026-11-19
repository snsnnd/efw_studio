# EFW Foundation Architecture

> 长期总目标与分阶段验收清单见 `docs/EFW_LONG_TARGET.md`。

## 1. Purpose

EFW is the execution foundation for the Studio product family. Studio describes
components, tasks, channels, devices, and algorithms; EFW owns the deterministic
runtime contract that executes those descriptions on a target platform.

EFW is not a replacement for Linux or an RTOS. It is a platform-independent
runtime core with backends for bare metal, an RTOS, and a real-time Linux
environment.

The foundation must satisfy these invariants:

- The core can build and run in a host test process without MCU headers.
- The real-time path uses fixed storage, numeric handles, and bounded work.
- Blocking I/O, string lookup, formatting, and interactive commands stay out of
  the real-time path.
- Interrupt code only records time, publishes bounded data, or releases work.
- Runtime registration is frozen before the system enters `RUNNING`.
- Every deadline miss, queue overflow, and device error has observable policy.
- Studio and every platform backend consume the same EFW task/channel contract.

## 2. Current State

The current `efw/` tree is a useful static-memory prototype with these layers:

| Layer | Current capability | Foundation gap |
| --- | --- | --- |
| Core | status codes, diagnostics, registries, bounded dependency graph, pools, containers, mailbox, lock-free SPSC channel | ownership and concurrency rules are still partial |
| Module | explicit registered/initialized/started/stopped phases, idempotent lifecycle calls, priority ordering, canonical Scheduler descriptor bridge, Module-owned fault observer/action route, and one non-blocking owner across lifecycle/poll/bridge configuration | cooperative only; target execution evidence is still pending |
| Scheduler | periodic release, canonical task descriptors, time provider, runtime/cycle statistics, deadline/budget/jitter policy, criticality escalation, ISR-safe release API | cooperative only; target timing evidence is still pending |
| Event | synchronous topics and platform-protected bounded MPSC fixed event queue with counters | no generic MPMC model; queue operations require an installed backend |
| HAL | static device wrappers and STM32 adapter | synchronous wrappers plus a UART DMA async adapter; other backends remain incomplete |
| Device/Algorithm | reusable sensor, actuator, and algorithm wrappers | lifecycle, numeric validation, and timing contracts are weak |
| State machine | explicit transitions and injected elapsed time | no system safety state or concurrency policy |
| Control plane | static text command console, trace, snapshots, LiteTune | must be isolated from hard real-time execution |

The first independent C11 build exposed a missing `<stdbool.h>` include in the
public core headers. This is now fixed as the first foundation change.

Studio v2 now emits `generated/efw_app.c`, `generated/efw_slots.c` and
`generated/efw_generated.h`. Search for `efw_runtime.c`,
`efw_app_generated_runtime_t`, `efw_app_generated_manifest_t`,
`efw_component_startup` or `efw_app_generated_register_scheduler_tasks` in
current Studio output returns none: the generated path uses App Runtime's
`efw_app_add_task()` for canonical `efw_task_descriptor_t` values, exposes
`efw_generated_prepare(platform_init)/configure/start/step/shutdown`, and does
not include internal scheduler headers. The F103 example is now v2 and its
uvprojx builds `efw_app.c`/`efw_slots.c`; the old `generated/efw_runtime.c/.h`
files have been deleted. The execution owner remains Scheduler tick; App Runtime
and the Module bridge are compositions, not additional dispatchers.

## 3. Target Layering

```text
Studio model and generated manifest
              |
       EFW control plane
   commands, parameters, trace
              |
       EFW deterministic core
 tasks, release, channels, state, safety
              |
        platform backend
 bare metal / RTOS / PREEMPT_RT Linux
              |
        HAL, DMA, IRQ, timer
```

### 3.1 Core

The core owns lifecycle, time, task release, channels, state machines,
diagnostics, handles, and bounded memory. It must not include STM32 HAL,
FreeRTOS, POSIX, sockets, or filesystem APIs.

### 3.2 Platform Backend

A backend supplies monotonic clocks, critical sections, atomics or memory
barriers, interrupt context detection, sleep/release primitives, watchdog hooks,
and asynchronous device completion.

Fault actions are also backend-owned. The core may request an idempotent
safe-state, watchdog trip, or reset through the bounded platform action
callback, but it does not perform device I/O, formatting, or implicit output
shutdown itself. Scheduler, Module, and App fault owners may opt into one
static action route; the route is attempted before the synchronous observer.
Scheduler exposes the action result in its borrowed event, while Module/App
record a failed action through bounded diagnostics. A backend may return
`EFW_ERR_UNSUPPORTED` for an action it has not configured; the target record
must distinguish that interface result from an observed hardware action.

The first backends should be:

1. Host deterministic simulator.
2. Bare-metal/STM32.
3. FreeRTOS or Zephyr.
4. PREEMPT_RT Linux.

### 3.3 Control Plane

Interactive commands, telemetry, LiteTune, Studio RPC, logging, and snapshots
run in a lower-priority context. Commands are validated in a staging area and
committed at a safe cycle boundary. They never write hard real-time state
directly.

## 4. Core Contracts

### 4.1 Lifecycle

The runtime lifecycle is:

```text
RESET -> CONFIGURING -> FROZEN -> RUNNING -> MAINTENANCE -> SAFE_STOP
```

Registries and bindings are mutable only in `CONFIGURING`. Handles, task tables,
channel layouts, and device ownership are frozen before `RUNNING`.
External registry pools cannot exceed their compiled handle-slot capacity, and
registration fails instead of silently succeeding when handle attachment fails.

Generated manifests keep symbolic names as the persistent source of truth.
Numeric handles are a per-initialization cache: resolve them after `efw_init()`
and all CONFIGURING registrations, store the current
`efw_lifecycle_get_epoch()` beside the cache, and discard/re-resolve the cache
when the epoch changes. Handles must not be serialized or reused after a new
`efw_init()`; configuration mutations must be finished before entering FROZEN.
Within one lifecycle epoch, a handle slot retires instead of wrapping its
generation back to a value that could collide with an old handle.

### 4.2 Tasks

The task descriptor supports optional deadline/budget telemetry today, and the
eventual descriptor must additionally contain:

- Numeric task ID and optional diagnostic name.
- Trigger type: periodic, event, or one-shot.
- Period and absolute deadline.
- Execution budget/WCET estimate.
- Priority and criticality class.
- Release and overrun policy.
- Callback-failure policy and bounded failure statistics.
- Callback and context.

The scheduler must record release lateness, runtime, deadline misses, skipped
releases, jitter, and policy actions. Jitter is the absolute change in start
lateness between consecutive executions of the same task; the first execution
reports zero jitter. Current Host support records deadline misses and budget
  overruns and supports bounded `RECORD`, `SKIP_NEXT`, and `FAIL_TICK`
overrun policies. A `SAFETY` task escalates callback errors and deadline/budget
  violations to `FAIL_TICK`; other criticality levels follow their configured
  policies. Callback failures can otherwise fail the tick, pause the task, or be
  recorded and ignored for the current tick. A task must never be allowed to
  block the whole system without an explicit platform/backend decision. The
  application may bind one configuration-only fault owner callback; it receives
  one synchronous read-only event per task execution, with callback, budget,
  deadline, explicit `SAFETY` escalation flags, and the optional platform-action
  status. The observer does not alter the Scheduler's existing policy result and
  must not mutate task tables or retain borrowed event pointers.

Scheduler ticks and external release requests are rejected in `MAINTENANCE` and
`SAFE_STOP`; release pending state is read and written through the platform
critical-section hooks. Without a time provider, `tick(elapsed_ms)` advances a
virtual absolute clock by that delta; with a provider, the provider is sampled
once per tick. Task pause/resume remains available before `SAFE_STOP` for
controlled runtime configuration. Trace dispatch is synchronous; replacing the
trace callback from inside a trace callback is ignored until dispatch returns.

The optional platform cycle-counter contract is separate from the millisecond
release clock. A backend supplies a free-running `uint32_t` counter and its
frequency; Scheduler takes exactly one start and one end sample around each
executed callback, computes the unsigned wrap-safe delta, and converts it to
microseconds with conservative upward rounding. The provider read boundary is
not subtracted from the measured callback interval. Leaving the counter unset
disables cycle sampling and preserves the existing `time_us` runtime fallback;
Host cycle values are test instrumentation only and are not MCU WCET evidence.

When a platform backend is installed, entering `SAFE_STOP` first requests its
idempotent safe-state action. `EFW_ERR_UNSUPPORTED` preserves compatibility for
backends without an action, while any other action failure is returned to the
caller and the lifecycle still enters `SAFE_STOP` as the command barrier.

### 4.3 Channels

EFW will expose two distinct channel types:

- `latest-value mailbox`: for current state; old values may be replaced.
- `bounded event queue`: for commands and one-shot events; overflow is explicit.

Each channel needs a fixed capacity, ownership model, sequence, timestamp, and
drop/overflow counters. The first concurrent implementation should explicitly
support SPSC channels before attempting general MPMC behavior.

The current SPSC channel contract is explicit:

- the application owns the backing buffer and keeps it alive for the channel;
- producer and consumer identity tokens are borrowed and checked when bound;
- absolute producer/consumer counters may wrap; separate owner-local physical
  cursors keep arbitrary legal capacities FIFO-safe across that wrap;
- initialization is allowed only in `CONFIGURING`;
- push/pop are allowed only in `RUNNING`;
- count/stat inspection is read-only and allowed after initialization;
- clear is allowed in `CONFIGURING` or quiescent `MAINTENANCE` and preserves
  cumulative counters;
- `SAFE_STOP` freezes push, pop, clear, and reinitialization.

The latest-value mailbox follows the same lifecycle boundary: initialization is
CONFIGURING-only, publish is RUNNING-only, read remains available for
inspection after initialization, clear is limited to CONFIGURING/MAINTENANCE,
and SAFE_STOP rejects publish, clear, and reader reinitialization. Its storage,
publisher, and per-reader identity tokens are borrowed and never freed by EFW.
The unbound snapshot read is intended for inspection; cursor-based reads require
an initialized reader and its matching consumer token.

The Host test suite also exercises one publisher and one reader concurrently;
payload copies must remain internally consistent under the platform critical
section. This does not claim a general MPMC mailbox contract.

The bounded event queue has multiple producers serialized by platform critical
sections and one borrowed, token-bound consumer. Queue initialization is
CONFIGURING-only, posting and processing are RUNNING-only, and count/stat
inspection remains read-only after initialization. A platform backend must be
installed before queue mutation, processing, count, or stats inspection so the
declared critical-section serialization exists. Named-event validation is
bounded by the configured name capacity; ISR posting never parses names or
invokes callbacks. The unowned process wrappers are valid only for a queue
initialized with a NULL consumer token. Synchronous topic publication rejects
empty data buffers and blocks recursive/concurrent topic publication while a
subscriber callback is active.

The fixed-block pool keeps caller-owned storage and O(1) allocation/free. It
rejects use before successful initialization and validates pool-external or
misaligned release pointers without undefined pointer subtraction. New code can
use `efw_pool_init_tracked()` with a caller-owned allocation bitmap to reject
double-free in O(1); the legacy `efw_pool_init()` form remains intentionally
untracked and requires the caller to avoid double-free. Pool mutation is not
internally synchronized, so its owner/critical-section boundary remains an
application contract.

#### External storage and callback lifetime matrix

The following table is the ownership boundary for the fixed-storage and
control-plane APIs. EFW never frees a borrowed pointer. A caller that uses a
stack, static, or pooled buffer must keep it alive for the stated interval and
must provide the required single owner or external critical section.

| Object/path | Caller keeps alive | EFW may retain/use | Caller may reuse or release |
| --- | --- | --- | --- |
| Event queue post | `data` only until `post`/`post_isr` returns; named `event_name` only until `post_named` returns | Copies the bounded payload/name into the internal queue; topic callback data is valid only for that callback | Payload/name may be reused after the call returns; a subscriber must copy data it needs later |
| Topic publish | `data` until `publish` returns | Synchronous subscribers may inspect it during the call only | Reuse/release after every callback returns; recursive/concurrent publish is rejected |
| SPSC Channel | Backing `buffer` from successful init until clear/reinit; producer input until push returns; consumer output for the pop call | Uses backing slots while queued; copies one input on push and one item to output on pop | Reuse input after push returns; reuse a consumed slot after pop returns; clear/reinit requires producer and consumer quiescence |
| Mailbox | Backing `buffer` and configured owner tokens from init until reinit; publish input until publish returns; read output for the call | Keeps the latest value in caller storage; copies under the platform critical section | Reuse input after publish/read returns; clear does not free or invalidate storage; readers must not run with init/clear/publish outside the declared single-publisher model |
| Pool | Backing block storage and optional allocation bitmap while initialized | Returns block addresses and writes free-list/bitmap metadata; never frees storage | A block may be reused only after `efw_pool_free`; reinit requires no outstanding blocks and caller synchronization |
| Async HAL request | Request object, `buffer`, and optional `context` from `start` success until terminal completion/failure/cancel | Borrows buffer/context while request is `PENDING`; does not copy or free them | Change/reuse/release only after a terminal state; context may change only while not pending |
| Command output | Bytes passed to `write` only for the callback duration | Calls the writer synchronously; does not retain the byte pointer | Writer must finish or copy/queue bytes before returning; an asynchronous transport owns its copied queue |
| Module registry | `ops`, its `name`/`ctx`/callbacks, and a caller-owned module pointer pool while registered; Module bridge names/context until bridge unregister | Registry retains the complete borrowed `ops` pointer; Scheduler copies bridge config/descriptor while retaining module callback/context pointers | Unregister before releasing or reusing `ops`/pool; release bridge-borrowed names/context only after bridge unregister |
| Generated task/topic manifest | `runtime` and each registered task `name`/`fn`/`ctx` until task unregister; manifest wrapper/descriptor array only for registration; topic metadata/data only for publish | Scheduler copies each descriptor/config but retains borrowed name/callback/context pointers; Event uses topic payload only during synchronous publish | Reuse manifest/descriptor wrapper storage after registration; release runtime and task names/contexts only after unregister; topic metadata/payload may be reused after publish returns |

This matrix deliberately distinguishes copied message paths from borrowed
storage paths. It does not turn Event or Mailbox into a general MPMC contract:
Event remains MPSC with one consumer, Channel remains SPSC, and Mailbox keeps
one publisher with read-only consumers.

State-machine runtime operations return `EFW_ERR_NOT_READY` in `RESET` and are
frozen in `SAFE_STOP`; transition-table replacement remains CONFIGURING-only.
Failed `on_enter` transitions restore the previous state and do not report a
successful transition.

App Runtime now has a Host synthetic soak (`efw_app_soak_test`): a raw descriptor
plus a Scheduler-bridged Module run for 100,000 ticks, followed by repeated
prepare/start/stop epochs. This proves stable task ownership and stop/restart on
Host; it is not target long-run or HIL evidence.

Manual Module pump symbols (`efw_module_poll`, `efw_module_poll_handle`,
`efw_module_poll_all`) are test/benchmark compatibility only. They are guarded by
`EFW_ENABLE_MODULE_MANUAL_POLL` (default 0) and the Host test build sets it to 1;
production and generated builds contain none of these symbols. Scheduler bridge
remains the only Module poll owner in the production/generated path.

### 4.4 I/O

Synchronous I/O is allowed during initialization and non-real-time maintenance.
Real-time device APIs must provide start, busy, completion, error, and cancel
semantics, normally backed by IRQ or DMA. Control code reads completed samples
and submits new requests; it does not wait on a bus.

`SAFE_STOP` is a fail-safe barrier for device commands: HAL init/read/write/ioctl,
COMM open/send/recv, Sensor init/read, and Actuator init/enable/write return
`EFW_ERR_INVALID_STATE`. COMM close and Actuator disable remain available for
shutdown. A HAL cannot be unregistered while a COMM, Sensor, or Actuator still
references its name; the operation returns `EFW_ERR_BUSY` instead of leaving a
dangling cross-registry dependency.

COMM follows the same rule: it cannot be unregistered while a Sensor or
Actuator still references its name.

### 4.5 State Machine Boundary

`efw/include/efw/logic.h` 的 `efw_sm_*` 是调用方持有的独立值类型工具，不是
Scheduler/Module 的第二套执行引擎，也不被 v2 生成器使用。蓝图状态机由 Studio
生成器内联生成状态表与 `switch` 派发，不调用 `efw_sm_*`；`EFW_ENABLE_STATE_MACHINE`
只决定是否编译该独立工具。当前示例关闭该开关，生成路径仍可完整工作。后续若要让
库内 `efw_sm_*` 成为公共运行时契约，需要单独的设计、目标证据和 API 决策。

### 4.6 Fast-Path Rules

The following are forbidden in a hard real-time task or ISR:

- dynamic allocation or pool mutation without a declared ownership boundary;
- string lookup or registry mutation;
- `printf`, `snprintf`, `sscanf`, or protocol parsing;
- blocking UART/I2C/SPI/ADC calls;
- synchronous arbitrary subscriber callbacks;
- unbounded loops or unbounded fan-out.

## 5. Implementation Roadmap

### Phase 0: Build and Test Baseline

- Keep the public headers self-contained.
- Add an independent CMake target for `efw/`.
- Build with C11 and warnings enabled.
- Add Host smoke tests and CTest registration.
- Add static assertions for every configurable capacity.
- Add boundary tests for scheduler, event queue, pool, registry, and state machine.

### Phase 1: Lifecycle and Platform Contract

- Add explicit runtime lifecycle state.
- Add platform time, critical-section, atomic/barrier, and ISR-context hooks.
- Freeze registries at the transition to `RUNNING`.
- Use numeric handles in runtime paths; retain names for configuration and trace.
- Define external buffer and callback ownership rules.

### Phase 2: Unified Scheduler

- Make Module a task owner/descriptor instead of a second polling runtime.
- Keep Module `init -> start -> poll -> stop` phases explicit and idempotent.
- Stabilize priority, deadline, budget, criticality, overrun, and callback-failure
  policies across Host and target backends.
- Make release from ISR set bounded flags or queue entries only.
- Define deterministic ordering and missed-release behavior.
- Preserve the current statistics as the compatibility surface where useful.

### Phase 3: Channels and State

- Split synchronous topic callbacks from asynchronous channels.
- Refine the latest-value mailbox and bounded event queue into explicit channel
  ownership and concurrency contracts; use the lock-free SPSC channel before
  attempting general MPMC behavior.
- Add sequence/timestamp/drop statistics.
- Define state-machine transition failure and safe-state behavior.

### Phase 4: Async HAL

- Bind the generic async request contract to UART DMA first, then extend it to
  I2C, SPI, ADC, and timer capabilities.
- Add the remaining DMA/IRQ completion adapters; STM32 UART completion helpers
  are now available while BSP channel/IRQ setup remains target-owned.
- Add bus ownership and cancellation rules.
- Keep blocking helpers outside the real-time API.

The STM32 adapter now covers UART, I2C master DMA, SPI DMA, ADC sample DMA,
and one-shot timer periods with one active borrowed request per peripheral.
I2C address and optional SPI full-duplex buffers are borrowed request context;
ADC requests use uint32_t sample slots. Completion/error forwarding remains
BSP-owned, so a target must enable and route the relevant peripheral IRQ/DMA
callbacks before using an adapter.

For STM32G4 targets such as the Lanqiao CT117E-M4 (STM32G431RBT6),
`STM32G431xx`/`STM32G4xx` selects `stm32g4xx_hal.h` automatically. The board
profile should keep SWD on PA13/PA14 and use the board's USART1 PA9/PA10,
ADC, and an available timer for the first hardware smoke test; the board's
common PB6/PB7 software-I2C and LCD/LED shared pins are not assumed to be
available for generic DMA validation.

### Phase 5: Studio Integration

- Generate canonical `efw_task_descriptor_t` values, channel schemas, and
  handles through App Runtime (`efw_app_add_task`). The generated v2 path owns
  tasks this way and no longer includes internal scheduler headers or a
  compatibility pump.
- The F103 example is migrated to v2 and its uvprojx builds the generated
  App Runtime path; an AC6 UV4 regression currently reports 0 errors. This is
  build/link evidence, not flashed runtime or HIL evidence.
- Run the same graph on the Host simulator and the target backend.

### Phase 6: Platform Backends and HIL

- Complete the remaining bare-metal and STM32 release/IRQ adapters.
- Add an RTOS adapter using static tasks and queues.
- Add PREEMPT_RT Linux with absolute-time releases and isolated control threads.
- Measure jitter, worst-case runtime, queue latency, and deadline misses on target.

## 6. First Implementation Batch

The first batch intentionally does not add RTOS support or change scheduling
semantics. It establishes a trustworthy build and verification loop:

1. Fix public C header self-containment.
2. Add the EFW-only CMake build.
3. Add a deterministic Host smoke test for `efw_init`, scheduler time, and event queue flow.
4. Make the baseline build a prerequisite for later scheduler and channel work.

Success criteria:

- `cmake -S efw -B build/efw` succeeds.
- `cmake --build build/efw` succeeds with C11 warnings enabled.
- `ctest --test-dir build/efw --output-on-failure` succeeds.
- No Studio or MCU headers are required for the Host target.

## 7. Non-Goals for the Foundation Pass

- Do not add one OS thread per module.
- Do not add FreeRTOS before the core task/channel contracts are stable.
- Do not expand the device catalog before the core build and tests are reliable.
- Do not make LiteTune part of the deterministic scheduler.
- Do not preserve duplicated Studio runtime semantics after EFW integration begins.
