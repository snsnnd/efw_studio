# EFW / Studio Agent Handoff

## 0. Continuation Mission — Read This Before Touching Code

### North-star goal

Build and repeatedly validate EFW as a deterministic, platform-independent
real-time runtime foundation for EFW Studio: one statically bounded execution
model must run on Host and on a real STM32 target, with explicit lifecycle,
ownership, concurrency, timing, fault, and safe-state contracts. Every runtime
optimization must end in a reproducible Host regression and, when it affects a
target path, a real hardware capture or an explicitly recorded hardware blocker.

This is an ongoing engineering mission, not a request to make the current test
suite green once. The next agent should keep improving EFW in small, reviewable
steps and keep the G431 command target as the first safe hardware validation
vehicle.

### Non-negotiable contracts

- Static storage only in real-time paths and ISRs; no `malloc`, `free`, hidden
  allocation, or per-Module OS thread.
- `Event` is bounded MPSC with platform critical-section serialization;
  `Channel` is SPSC; `Mailbox` is latest-value fixed storage. Do not claim or
  introduce a generic MPMC primitive without a separate design decision.
- ISR paths only copy bounded data, publish bounded state, or forward completion;
  they must not parse commands, format text, invoke application callbacks, or
  perform blocking output.
- Command handlers and formatting execute in the lower-priority application
  context. UART output must use application-owned stable storage or a synchronous
  copy before the handler returns.
- Preserve Host portability, lifecycle guards, generation-checked handles,
  dependency protection, regression tests, and `generated/` contents. Do not
  modify generated output as a shortcut.
- The repository G431 first-pass target may exercise only UART, ADC, TIM6, DWT,
  scheduler/console, and optional safe display paths. Do not initialize or drive
  motors, relays, PWM, I2C, or SPI. I2C/SPI require confirmed board pinmux and
  jumper assignments before enable. LiteTune remains a separate binary protocol.
- A compile, link, or Host test result is not hardware evidence. Keep build-only,
  temporary-probe, and repository-target HIL results separate in the record.

### Working discipline

1. Read `docs/EFW_FOUNDATION.md`, `docs/EFW_LONG_TARGET.md`, this file, and the
   relevant public header before changing an API.
2. State the contract and add a failing/boundary test before changing behavior.
3. Make the smallest implementation change that satisfies the test; avoid
   speculative framework abstractions.
4. Run the focused test, then the full Host matrix, aggregate/feature builds,
   and the target build when target-visible code changed.
5. If hardware is available, flash the repository-owned G431 image, capture raw
   UART and SWD/debug evidence, and record board/programmer/tool versions. If it
   is not available, record the exact blocker rather than extrapolating.
6. Update this handoff and the relevant roadmap document after each meaningful
   milestone so another agent can resume without reconstructing the session.

## 1. Read This First

Workspace: `/mnt/d/efw_studio`

Handoff update: 2026-10-21. The workspace has no useful committed baseline; the
working tree contains the active implementation and many untracked project
files. Preserve it in place and inspect before editing.

Continuation validation on 2026-10-21 added direct Scheduler/Module/State
Machine enumeration, ISR task-context rejection, and stale-epoch assertions.
The current Host, sanitizer, static-analysis, and G431 build evidence is
recorded in section 5; historical board captures below remain separate from
this continuation because no debug probe or serial device is connected now.

The current task is to turn `efw/` into the deterministic runtime foundation
used by EFW Studio and target backends. Read these documents before changing the
architecture:

- `docs/EFW_FOUNDATION.md`: authoritative foundation architecture and roadmap.
- `docs/EFW_LONG_TARGET.md`: long-running implementation target, milestones, and
  release gates.
- `docs/ARCHITECTURE.md`: Studio service/UI architecture.
- `STUDIO_REFACTOR_PLAN.md`: historical Studio implementation plan.

The foundation optimization is being implemented incrementally. The next agent
must continue the current EFW/runtime mission, not restart Studio work or add an
RTOS immediately. The current active loop is: contract -> Host test -> smallest
implementation -> full regression -> G431 build/HIL evidence.

### 1.1 Tool locations and reproducible usage

Run repository commands from `/mnt/d/efw_studio` unless a command explicitly
changes directory. First check the environment instead of assuming that a local
tool is on `PATH`:

```bash
cd /mnt/d/efw_studio
command -v cmake ctest gcc arm-none-eabi-gcc arm-none-eabi-nm setarch
```

The currently recorded tool locations are:

- System tools: `cmake`, `ctest`, `gcc`, `arm-none-eabi-gcc`,
  `arm-none-eabi-nm`, and `setarch` are expected through `PATH`. The ARM GNU
  tools are used for syntax/link/size checks, not for Host CTest execution.
- Local LLVM 14 tools: `/mnt/d/efw_studio/.tools/llvm-14/usr/lib/llvm-14/bin/`
  contains `clang`, `clang-tidy`, `scan-build`, `scan-build-py`, and
  `llvm-symbolizer`. They are intentionally not assumed to be globally
  installed or on `PATH`.
- Local Cppcheck: `/mnt/d/efw_studio/.tools/cppcheck-2.7/cppcheck`.
  Its companion data tree is `/mnt/d/efw_studio/.tools/cppcheck-data`.
- Local analysis build trees: `.tools/build-clang`,
  `.tools/build-clang-analyze`, `.tools/build-clang-asan`,
  `.tools/build-clang-msan`, and `.tools/build-clang-tsan`. These are generated
  artifacts, not source; do not delete `.tools` wholesale because it also holds
  the tool installations.
- STM32 target tools: `arm-none-eabi-*` and `pyocd`. The G431 Makefile is the
  source of truth for the image and flash target. At the time of this handoff,
  `arm-none-eabi-gcc`, `arm-none-eabi-nm`, `arm-none-eabi-size`, and `pyocd` are
  available; `pyocd list` reports no connected debug probes. A missing probe or
  disconnected board is a hardware blocker, not a reason to alter the target.
- Serial capture: the repository has no mandatory capture script. If pyserial is
  available, `python -m serial.tools.miniterm <PORT> 115200` is a simple option;
  otherwise use the approved terminal/capture tool and record its name, port,
  baud, framing, and raw transcript. The historical session used a DAPLink
  bridge exposed as `COM5`; do not assume that port exists in a new session.

Useful local-analysis setup:

```bash
cd /mnt/d/efw_studio
export EFW_ROOT="$PWD"
export LLVM_ROOT="$EFW_ROOT/.tools/llvm-14"
export LLVM_BIN="$LLVM_ROOT/usr/lib/llvm-14/bin"
export LD_LIBRARY_PATH="$LLVM_ROOT/usr/lib/x86_64-linux-gnu:$LLVM_ROOT/usr/lib/llvm-14/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$LLVM_BIN:$EFW_ROOT/.tools/cppcheck-2.7:$PATH"
clang --version
clang-tidy --version
cppcheck --version
```

The `LD_LIBRARY_PATH` export is required for the bundled Clang binaries on
this workspace; without it they may fail to locate `libclang-cpp.so.14` even
when `PATH` is correct.

Use the existing CMake recipes as the baseline. For a fresh local Clang build:

```bash
cmake -S efw -B .tools/build-clang \
  -DCMAKE_C_COMPILER="$LLVM_BIN/clang" -DCMAKE_BUILD_TYPE=Debug
cmake --build .tools/build-clang --parallel
ctest --test-dir .tools/build-clang --output-on-failure
```

For static analysis, run the analyzer around the build rather than treating
warnings as runtime evidence:

```bash
scan-build --status-bugs cmake --build .tools/build-clang-analyze --clean-first
cppcheck --enable=warning,style,performance,portability \
  --std=c11 --suppress=missingIncludeSystem -Iefw/include efw/src efw/tests
```

Cppcheck style/portability findings are review input, not permission to weaken
contracts or blindly add suppressions; compare them with the existing baseline.

For Clang sanitizer trees in this WSL environment, use the existing build-tree
conventions and, where shadow-memory mapping requires it, run the test command
as `setarch "$(uname -m)" -R ctest ...`. The recorded TSan result is **not** a
valid full pass: without ASLR changes it fails with `unexpected memory mapping`,
and the concurrent tests still hit a Clang 14 runtime `DEADLYSIGNAL` under the
workaround. Do not convert that environment failure into a claimed race-free
result; use a supported runtime/host for the next TSan attempt.

For the G431 target, use only the repository Makefile commands unless a probe
session requires an explicitly recorded equivalent:

```bash
cd /mnt/d/efw_studio/examples/stm32_g431_cmd_demo
make -j2
make size
make flash                 # only with the correct board/probe connected
```

`make flash` invokes `pyocd flash -t stm32g431rbtx ...`. Inspect `pyocd list`,
the board identity, and the image hash before flashing. Use `arm-none-eabi-size`
and `arm-none-eabi-nm` for image evidence; use UART plus SWD/debugger readback
for target behavior. Never infer target WCET, stack margin, electrical safety,
or DMA completion from a Host benchmark or a successful link alone.

## 2. Scope and Decisions

- `efw/` is the actual framework core.
- `efw_studio/` is the editor, project model, analyzer, and generator.
- `examples/` contains target examples and generated runtime output.
- The core must support bare metal, an RTOS, and PREEMPT_RT Linux through
  backends; it must not depend on any one OS.
- Static storage and bounded work are the default. Do not introduce `malloc` in
  real-time paths.
- Do not create one operating-system thread per module.
- Do not add FreeRTOS or Zephyr before the core task/channel contracts stabilize.
- Control/debug/LiteTune traffic must remain outside the hard real-time path.
- Studio keeps a compatibility generated runtime pump, but the STM32 generator
  also emits a borrowed `efw_app_generated_manifest_t` containing canonical
  Scheduler task descriptors and topic metadata. The manifest is exposed by
  generated accessors and is registered through an all-or-nothing App Runtime
  adapter; the manifest wrapper/descriptor array is borrowed for registration,
  while Scheduler copies descriptors by value and name/callback/context
  pointers remain borrowed until task unregister.
- `efw_app_generated_runtime_t` remains the narrow init/tick compatibility
  boundary. The old helper registers one wrapper task; the new batch helper
  registers individual generated tasks and rejects a second binding for the
  same runtime. Generated topic publication forwards exact-size payloads to the
  synchronous EFW Event API.
- Host integration tests cover both paths. The compatibility wrapper period is
  its pump cadence; manifest task periods are Scheduler descriptor periods.
- Preserve existing public APIs when practical; if a contract must change, add
  tests and document the migration instead of silently changing semantics.

## 3. Work Completed

### EFW Foundation

- Added `docs/EFW_FOUNDATION.md` with:
  - target layering;
  - runtime lifecycle;
  - task, channel, I/O, and fast-path contracts;
  - Phase 0 through Phase 6 roadmap;
  - explicit non-goals.
- Fixed public C header self-containment by adding `<stdbool.h>` to
  `efw/include/efw/core/common.h`.
- Added `efw/CMakeLists.txt` with:
  - C11 static library target;
  - default non-debug build;
  - optional `EFW_ENABLE_DEBUG_BUILD` build;
  - Host smoke test and CTest registration;
  - GCC/Clang and MSVC warning flags.
- Added `efw/tests/efw_smoke_test.c` covering:
  - `efw_init()`;
  - injected scheduler time;
  - periodic task release;
  - event queue post/process and topic callback;
  - failure behavior that still works under `NDEBUG`.
- Added `build/` to `.gitignore`.
- Added explicit runtime lifecycle state and Host tests for valid and invalid
  transitions.
- Added the platform contract for monotonic time, critical sections, memory
  barriers, and ISR-context queries, plus a deterministic Host backend.
- Added baseline boundary tests for registry names/capacity, scheduler provider
  initialization and time wraparound, and event queue overflow/invalid sizes.
- Fixed the `efw_name_eq(NULL, NULL)` edge case and scheduler time-provider
  initialization ordering exposed by those tests.
- Made each scheduler tick sample its external millisecond time source once and
  share that immutable timestamp across all tasks in the tick.
- Added `efw_scheduler_request_release()` as a bounded numeric-handle release
  request path for external events/ISR contexts; it only publishes a pending
  flag through the platform critical-section and barrier hooks.
- Added a platform-protected event queue producer/consumer boundary and the
  fixed-size `efw_event_queue_post_isr()` path; queue callbacks still execute
  outside the critical section.
- Added event-queue lifecycle guards: initialization is CONFIGURING-only,
  posting and processing are RUNNING-only, and count/stat inspection remains
  available after initialization.
- Added an optional borrowed single-consumer token for event queue initialization
  and processing; unowned wrappers remain bound to a NULL token.
- Added explicit single-consumer reentrancy protection and bounded queue
  statistics: accepted, dropped, processed, and high-watermark counts.
- Added the fixed-storage latest-value mailbox with sequence, timestamp,
  overwrite statistics, task publishing, ISR publishing, and per-consumer
  sequence/missed-update tracking.
- Added a fixed-storage C11 atomic SPSC channel with bounded capacity, ISR
  producer path, FIFO order, and atomic queue statistics.
- Hardened the fixed-block pool against uninitialized use and invalid external
  pointers, and added a dedicated pool boundary test.
- Defined and tested SPSC ownership/lifecycle rules: borrowed storage and owner
  tokens, CONFIGURING-only initialization, RUNNING-only push/pop, read-only
  inspection after initialization, CONFIGURING/MAINTENANCE clear, and SAFE_STOP
  freeze.
- Applied the same lifecycle boundary to the latest-value mailbox, with borrowed
  storage/publisher/reader tokens and publish/clear restrictions covered by
  lifecycle tests.
- Added generation-checked numeric handles for HAL, COMM, sensor, actuator,
  algorithm, and scheduler runtime paths while retaining name APIs for config
  and diagnostics.
- Aligned external registry pool capacities with their fixed numeric-handle
  slots and propagated handle-attachment failures instead of accepting
  unresolvable registrations.
- Added `efw/tests/efw_handle_test.c` covering cross-registry, stale, reordered,
  frozen, and reinitialization-invalidated handles.
- Added generation-checked numeric handles for Module and State Machine external
  control, including direct runtime operations and state inspection without
  repeated name lookup.
- Added `efw/tests/efw_module_state_handle_test.c` covering module priority
  reordering, state-machine removal, cross-registry rejection, frozen runtime
  operations, and reinitialization invalidation.
- Hardened state-machine registration and transition tables, restored the prior
  state after failed entry callbacks, and froze tick/transition/time mutation in
  SAFE_STOP.
- Defined manifest handle caching: names remain the persistent source of truth,
  numeric handles are resolved only during CONFIGURING, and
  `efw_lifecycle_get_epoch()` invalidates caches after `efw_init()`.
- Added fixed-capacity static assertions, `size_t` diagnostic indexing, and a
  whole-archive/full-source link test; the CMake target now links `m` explicitly.
- Added ISR-context guards to ISR-only platform paths, atomic Host critical
  sections, scheduler fallback-time coverage, and stable scheduler slot/handle
  resolution.
- Added `SAFE_STOP` command barriers for HAL, COMM, Sensor, and Actuator APIs;
  shutdown-only COMM close and Actuator disable remain allowed.
- Added a static bounded dependency graph and `EFW_ERR_BUSY` protection so HAL
  unregister cannot invalidate COMM, Sensor, or Actuator name bindings.
- Added `efw_comm_unregister()` with Sensor/Actuator dependent-reference checks
  and stale-handle regression coverage.
- Prevented numeric-handle generation wraparound by retiring a slot at the
  12-bit generation limit until the next lifecycle epoch.
- Added optional scheduler `deadline_ms`/`budget_us` fields with deadline-miss,
  runtime, and budget-overrun telemetry; legacy task definitions use period-based
  defaults.
- Added scheduler criticality classes and bounded `RECORD`, `SKIP_NEXT`, and
  `FAIL_TICK` overrun policies, including deterministic smoke coverage.
- Added bounded callback-failure policies (`FAIL_TICK`, `PAUSE_TASK`, and
  `RECORD`) with callback status/failure counters; `SAFETY` tasks escalate
  callback errors and deadline/budget violations to `FAIL_TICK`.
- Added a configuration-only Scheduler fault owner callback. Each callback,
  budget, or deadline fault produces one borrowed read-only event; combined
  faults are coalesced into one flag set, and `SAFETY` escalation is explicitly
  marked without changing the existing tick policy result.
- Added Module and App-runtime fault ownership boundaries. Modules may provide
  a static fault observer for init/start/poll/stop callback failures, while the
  App runtime exposes a boundary observer for manifest, update, and invalid
  generated-runtime calls. Both observers remain synchronous and bounded, and
  each owner can opt into one static backend-action route; Scheduler exposes
  its action result in the borrowed event and Module/App record failed actions
  through diagnostics. Scheduler timing faults remain owned by the Scheduler
  fault handler.
- Added Event topic payload validation and an atomic publication guard to prevent
  recursive or concurrent synchronous subscriber dispatch.
- Added `efw_host_concurrency_test.c` to exercise nested and multi-threaded Host
  critical sections without implying that registry mutation is generally safe.
- Added Module runtime guards that reject init/start/poll in `SAFE_STOP` while
  keeping stop operations available for shutdown.
- Added `efw_module_register_scheduler_task()` as a bounded Module-to-Scheduler
  poll bridge; the dependency graph prevents its Module from being unregistered
  while the task still borrows the Module descriptor.
- Added `efw_mailbox_concurrency_test.c` for one-publisher/one-reader payload
  consistency and fixed the CMake whole-archive test target dependency ordering.
- Added a platform-neutral HAL async request contract with borrowed buffers,
  adapter context, PENDING/COMPLETE/ERROR/CANCELED states, IRQ/DMA completion
  helpers, and SAFE_STOP cancellation coverage in `efw_async_hal_test.c`.
- Added `efw_cmd`, a transport-neutral static line console for the control plane:
  built-in `help`/`status`/`echo`, static application command descriptors,
  segmented input, CR/LF, echo, backspace, bounded argument parsing, and no
  dynamic allocation. Command handlers are explicitly non-ISR and lower priority.
- Added the STM32 HAL UART DMA adapter: TX/RX start, direction-specific abort,
  completion/error forwarding, one active request per UART, and configurable
  HAL header selection for STM32 families. DMA channel/IRQ setup remains owned
  by the BSP; user HAL callbacks forward to the EFW adapter helpers.
- Generalized the single-owner async slot contract in `efw/hal/async.*`:
  adapters claim only already-PENDING requests, return `EFW_ERR_BUSY` without
  changing the slot's current request, and share release/finish helpers.
  Terminal callback paths now convert an invalid completion length into
  `EFW_ERR_RANGE` instead of leaving a released adapter slot with a PENDING
  request.
- Added a bounded Module poll-dispatch guard: Scheduler-owned and direct Module
  polling share one non-reentrant execution owner, so a poll callback that calls
  `efw_module_poll*()` receives `EFW_ERR_BUSY` instead of running a hidden
  second loop.
- Extended the STM32 adapter with static single-owner async contracts for I2C
  master DMA, SPI transmit/receive DMA, ADC sample DMA, and one-shot timer
  periods. I2C requests borrow validated 7-bit address options; SPI requests
  support TX-only, RX-only, and optional full-duplex borrowed buffers; ADC
  requests use uint32_t sample slots. Each adapter exposes start/busy,
  completion, error, and cancellation forwarding without dynamic allocation.
- Integrated the existing STM32F103C8 USART3 example with the UART adapter:
  - DMA1 Channel 2/3 TX/RX initialization and IRQ forwarding;
  - an STM32 platform backend for time, critical sections, barriers, and ISR
    detection;
   - static `uart3` HAL registration and lifecycle setup;
   - telemetry callback ownership that keeps the existing IT path unless an EFW
     DMA request is active.
- Added Fake HAL host coverage for the STM32 UART, I2C, SPI, ADC, and timer
  adapters, including DMA/IRQ start/busy/complete/error/cancel, borrowed
  request-context validation, zero-length requests, SysTick sub-millisecond
  time conversion, synchronous UART timeout byte accounting, and the command
  writer's zero-length no-op behavior on the synchronous UART path. ADC and
  timer injection cases now also prove error/cancel failure leaves a request
  pending or releases it for reuse as appropriate.
- Added the generated-runtime callback adapter and Host coverage for optional
  init, required tick, callback ordering, and app-step timing traces. The F103
  example now uses this adapter for initialization and Scheduler dispatch.
- Added optional registration of the generated runtime as one EFW Scheduler task,
  with numeric-handle, first-release, lifecycle, and invalid-input coverage.
- Added the generated manifest boundary: STM32 previews emit canonical task
  descriptors, topic descriptors, runtime/manifest accessors, and EFW Event
  publish calls. Batch task registration is static, CONFIGURING-only, and
  transactional; duplicate pumps, rollback, unregistration, topic size checks,
  and a task-only/no-init generation case have Host coverage. Checked-in
  `generated/` files were not modified.
- Unified the execution-owner rule for the current bridge layer: a Scheduler-owned
  Module cannot also be pumped through direct `efw_module_poll*()` or
  `efw_module_poll_all()`, and a Scheduler-owned generated runtime rejects a
  duplicate direct `efw_app_generated_tick()` with `EFW_ERR_BUSY` while its
  handle remains valid.
- Added the canonical-descriptor lifecycle regression coverage for Module poll
  ownership, generated-runtime duplicate pumping, and Scheduler budget exactness
  (runtime equal to budget is not an overrun; strictly greater is).
- Added optional tracked fixed-block pools with caller-owned allocation bitmaps;
  tracked pools reject double-free in O(1), while legacy `efw_pool_init()` stays
  explicitly untracked and caller-owned.
- The F103 example now enables Scheduler, configures the STM32 platform time
  source, registers `generated_pump` while CONFIGURING, and calls
  `efw_scheduler_tick(0)` from the main loop. The generated STM32 header exports
  `EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS` from the model `tick_ms`, so the outer
  cadence is not duplicated as a handwritten target constant. ARM GNU
  syntax/link smoke passed. The Windows-side Keil project now selects the
  installed Arm Compiler 6.21 (`<uAC6>1</uAC6>`), and its native build produced
  an AXF/HEX/MAP with 0 errors; board execution remains unverified.
- Added a Host-only `runtime_manifest` analysis result containing immutable model
  metadata for generated tasks and topics. Generated STM32 previews now add the
  borrowed C manifest/accessors; the analysis result itself still owns no C
  pointers, EFW handles, Scheduler registrations, or Topic/Event storage.
- Added app-runtime failure trace coverage, Debug runtime size validation,
  LiteTune/async capacity assertions, and SPSC lock-free checks.
- Continued the M1/M2 audit while preserving the compatibility generated-runtime
  boundary:
  - one generated runtime now rejects a second Scheduler pump even when the
    diagnostic task name differs;
  - generated binding cleanup is covered across external task unregister and
    `efw_init()` epoch reset;
  - Module stop failure restores the Scheduler task's pre-stop active state
    instead of unconditionally resuming a task that was already paused;
  - Event queue mutation, processing, count, and stats now require an installed
    platform backend, preserving the declared MPSC/single-consumer critical
    section boundary;
  - SPSC channels now use independent producer/consumer physical cursors, so
    arbitrary legal capacities remain FIFO-safe when absolute uint32 counters
    wrap; a capacity-3 wrap regression covers the former overwrite defect;
   - Mailbox multi-reader replacement/wrap tests, Pool allocation-bitmap
     cross-byte tests, and Scheduler absolute-anchor/missed-release tests were
     added.
   - direct `efw_scheduler_init()` now tears down Scheduler-owned dependency
     edges before clearing its borrowed task descriptors; a Module can no longer
     remain falsely busy after an explicit same-epoch Scheduler reset;
   - canonical Scheduler descriptors are regression-tested with a stack-local
     descriptor object whose copied slot remains executable after registration;
     the borrowed name/context lifetime remains explicit.
    - M2 container boundaries now cover the maximum legal tracked Pool
      (`65534` blocks and the final allocation-bitmap byte), failed reinitialization
      preservation, a capacity-3 SPSC run across a uint32 counter wrap, and the
      fact that SPSC clear and Mailbox clear preserve cumulative statistics.
    - Scheduler M3 coverage now includes a 10,000-release Host long-soak, absolute
      release-anchor wraparound, missed-release/deadline/budget assertions, and
      explicit start-lateness jitter statistics. The platform contract now has an
      optional free-running cycle counter plus frequency; Scheduler samples it
      around callbacks and exposes cycle runtime maxima. The G431 backend binds
      DWT CYCCNT and the `perf` command reports the added Scheduler measurements.
- Completed the first concrete M4 platform fault-action pass:
  - Host fake-backend coverage now verifies successful repeated safe-state
    requests, rejects both positive and negative out-of-range action values,
    and verifies that a failed safe-state action still enters `SAFE_STOP` while
    returning the action error;
  - the repository G431 backend stops the ADC DMA and TIM6 probe and disables
    their IRQs for `SAFE_STATE`, maps `WATCHDOG_TRIP` to stopping the IWDG feed,
    and maps reset to CMSIS `NVIC_SystemReset`; the G431 IWDG/reset-history
    path now has target evidence;
   - the F103 backend sets both TIM3 PWM compares to zero, stops both PWM
     channels, and drives AIN1/AIN2/BIN1/BIN2/STBY low for `SAFE_STATE`; its
     watchdog action is likewise explicitly unsupported.
- Added the first fault-owner-to-platform-action policy pass:
  - Scheduler accepts one configuration-only trigger-mask/action route and
    reports the exact backend result in `efw_scheduler_fault_event_t` without
    changing the existing tick result;
  - Module has one configuration-only registry-level route, while App Runtime
    has one route that may be installed before `efw_init()` and is rejected
    after configuration freezes;
  - action attempts precede synchronous observers, use no allocation or text
    formatting, and failed actions are recorded with bounded diagnostics;
  - `efw_fault_policy_test` covers disabled/invalid policies, callback order,
    unsupported action results, and all three owner boundaries.

### Studio and Example Work Already Present

- Structured messages exist for `SensorSample`, `MotorCommand`, and
  `RobotStatus`.
- Studio validates topic data-port/record contracts.
- Generated topic runtime keeps sequence/latest-value compatibility behavior;
  regenerated STM32 output additionally forwards topic publication through the
  EFW Event boundary.
- Event subscriber components expose a `poll` port driven by the owning task.
- UART telemetry uses interrupt-driven transmit; ISR-side code only records
  completion/error state.
- OLED refresh is chunked into a cooperative 16-byte service.
- Existing Studio tests and generated STM32 example checks are passing.

Do not remove or replace these changes while working on EFW foundation code.

## 4. Current Architecture Snapshot

```text
Studio model / generated manifest
              |
        EFW control plane
              |
        EFW deterministic core
              |
      platform backend contract
              |
       HAL / DMA / IRQ / timer
```

The intended lifecycle is:

```text
RESET -> CONFIGURING -> FROZEN -> RUNNING -> MAINTENANCE -> SAFE_STOP
```

The intended channel split is:

- latest-value mailbox for current sensor/state values;
- bounded event queue for commands and one-shot events.

Studio integration is incremental. The current EFW implementation is a
static-memory prototype with these characteristics:

- registries and pools are static, with the runtime lifecycle and central
  mutation guards now explicit;
- scheduler is cooperative and periodic, with runtime statistics;
- event topics invoke callbacks synchronously;
- event queue has a fixed-size, platform-protected producer/consumer boundary,
  while topic callbacks remain synchronous;
- latest-value mailbox and lock-free SPSC channel have explicit borrowed-storage,
  identity-token, and lifecycle contracts;
- module lifecycle and scheduler remain separate owners of lifecycle/runtime
  state, but share the canonical task descriptor; Module and generated-runtime
  bridges enforce one execution owner for each bridged runtime;
- generated STM32 manifests can register individual descriptors and publish
  exact-size topics through EFW, while the legacy generated pump and its
  sequence/latest-value subscriber behavior remain for migration;
- STM32 HAL adapters retain synchronous helpers and now provide UART, I2C,
  SPI, ADC, and one-shot timer async adapters; DMA/channel/IRQ initialization
  remains BSP-owned;
- The G431 command target keeps the human-readable ASCII CLI but routes command,
  prompt, and asynchronous-result output through a caller-owned static `1536`
  byte TX ring and `HAL_UART_Transmit_IT()`. Queue-full output returns
  `EFW_ERR_BUSY`; the generic `efw_hal_uart_send()` contract remains synchronous
  outside this target adapter.
- The G431 LiteTune path is a separate `LITETUNE_DIAG=1` image: its UART ISR
  only forwards bounded RX bytes, its static TX buffer remains owned by the
  target until async completion, and `sync_all()` is called only by the
  application safe-cycle owner. The ordinary image does not compile the ASCII
  CLI or LiteTune adapter.
- debug and LiteTune code must be kept away from deterministic execution.

## 5. Verification Already Performed

Run from `/mnt/d/efw_studio`.

### Final Host validation closure (2026-10-21)

The Host rerun completed with no new EFW-core source changes after the focused
boundary regressions; the target-only additions and their separate gates are
recorded below:

- Current GCC Default/Release/policy/ASan-policy trees: `29/29` CTest tests each;
  current GCC Debug tree: `30/30`.
- Clang Debug/ASan/MSan reruns are blocked by the container's missing
  `libclang-cpp.so.14`; their prior baseline is not relabeled as a current pass.
- `scan-build --status-bugs` reported `No bugs found`; GCC `-fanalyzer` passed;
  Cppcheck checked `69` files and returned success with review-level
  style/portability findings only.
- Ordinary, `LCD_DIAG=1`, and `WATCHDOG_TEST=1` G431 images passed their size,
  undefined-symbol, and image-separation gates. The LCD image also passed the
  explicit undefined-symbol check.
- `examples/stm32_g431_cmd_demo/release.sha256` was not modified. Fresh ordinary
  image hashes remain different from that protected manifest, so the fresh image
  is not a release candidate.
- `pyocd list` reported `No available debug probes are connected`; no current
  flash, SWD readback, watchdog trigger, or UART capture was possible. TSan still
  has the documented Clang 14/container runtime failure and is not a valid pass.

### EFW Default Build

```bash
cmake -S efw -B build/efw -DCMAKE_BUILD_TYPE=Debug
cmake --build build/efw --parallel
ctest --test-dir build/efw --output-on-failure
```

Result: build succeeded and all twenty-nine non-debug EFW CTest targets passed.

### EFW Debug Build

```bash
cmake -S efw -B build/efw-debug -DCMAKE_BUILD_TYPE=Debug -DEFW_ENABLE_DEBUG_BUILD=ON
cmake --build build/efw-debug --parallel
ctest --test-dir build/efw-debug --output-on-failure
```

Result: debug sources compiled and all thirty EFW CTest targets passed.

### EFW Release/NDEBUG Build

```bash
cmake -S efw -B build/efw-release -DCMAKE_BUILD_TYPE=Release
cmake --build build/efw-release --parallel
ctest --test-dir build/efw-release --output-on-failure
```

Result: release build and all twenty-nine non-debug EFW CTest targets passed.

### Aggregate Embedded Compile Path

```bash
gcc -std=c11 -Wall -Wextra -Wpedantic -fsyntax-only \
  -Iefw/include efw/src/efw_all.c
```

Result: passed after the lifecycle, platform, numeric-handle, channel, event,
and scheduler ownership/lifecycle additions.

The same aggregate path also passes with `-Werror`.

### EFW Feature-Flag Builds

```bash
cmake -S efw -B build/efw-minimal -DEFW_BUILD_TESTS=OFF \
  -DCMAKE_C_FLAGS="-DEFW_ENABLE_HAL=0 -DEFW_ENABLE_COMM=0 -DEFW_ENABLE_MODULE=0 -DEFW_ENABLE_SENSOR=0 -DEFW_ENABLE_ACTUATOR=0 -DEFW_ENABLE_ALGORITHM=0 -DEFW_ENABLE_STATE_MACHINE=0 -DEFW_ENABLE_EVENT=0 -DEFW_ENABLE_SCHEDULER=0"
cmake --build build/efw-minimal --parallel

cmake -S efw -B build/efw-no-hal -DEFW_BUILD_TESTS=OFF \
  -DCMAKE_C_FLAGS="-DEFW_ENABLE_HAL=0 -DEFW_ENABLE_COMM=0 -DEFW_ENABLE_SENSOR=0 -DEFW_ENABLE_ACTUATOR=0"
cmake --build build/efw-no-hal --parallel
```

The library-only minimal build passes with all optional registries and runtime
subsystems disabled. The no-HAL build also passes with COMM, Sensor, and
Actuator disabled. Both configurations use static storage and `EFW_BUILD_TESTS=OFF`.

### EFW ASan/UBSan Build

```bash
cmake -S efw -B build/efw-sanitize -DCMAKE_BUILD_TYPE=Debug \
  -DCMAKE_C_FLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer" \
  -DCMAKE_EXE_LINKER_FLAGS="-fsanitize=address,undefined"
cmake --build build/efw-sanitize --parallel
ctest --test-dir build/efw-sanitize --output-on-failure
```

Result: sanitizer build succeeded and all twenty-nine non-debug EFW CTest targets passed,
including the deterministic fuzz harness.

Before the fault-owner policy regression, the Default, Debug, Release/NDEBUG,
and ASan/UBSan trees were rebuilt and each again passed `19/19`.

### Fault-owner policy regression (2026-10-20)

The new `efw_fault_policy_test` covers the bounded Scheduler trigger-mask route,
Module registry-level route, App Runtime route, disabled/invalid configuration,
action-before-observer ordering, and exact `EFW_ERR_UNSUPPORTED` propagation.
The refreshed Debug, Release/NDEBUG, ASan/UBSan, and Clang CTest trees each pass
`20/20`; the minimal Scheduler-disabled build, no-HAL build, GCC analyzer, and
Clang `scan-build --status-bugs` also pass. The existing Cppcheck diagnostics
remain style/portability baseline findings rather than runtime errors.

### STM32 HAL Adapter Syntax Check

The STM32 adapter was syntax-checked against the workspace STM32F103 HAL headers
with the HAL header selected explicitly through `EFW_STM32_HAL_HEADER`. The
adapter compiled with `-Wall -Wextra -Wpedantic -Werror`; the only suppressed
warning is the existing 32-bit CMSIS integer-to-pointer cast when compiling an
ARM header on the x86 Host.

The repository-owned next target is now
`examples/stm32_g431_cmd_demo/`: STM32G431RBT6, CMSIS-DAP download/debug,
USART1 on PA9/PA10, ADC1_IN5 on PB14, and TIM6. `hal_adapter.h` selects
`stm32g4xx_hal.h` automatically for `STM32G431xx`/`STM32G4xx`. The target BSP
owns the clock, DMA, NVIC, and callback forwarding configuration; it intentionally
has no `generated/` directory and does not initialize motors, relays, PWM, LCD,
I2C, or SPI.

The adapter also passed `arm-none-eabi-gcc -Wall -Wextra -Wpedantic -Werror`
syntax checks against a CT117E-M4 STM32G4 HAL tree with its usual ADC/TIM/UART
configuration, and with I2C/SPI explicitly enabled to cover those branches.

### CT117E-M4 STM32G431RBT6 Hardware Smoke

The temporary ARM GCC smoke image used the CT117E-M4 reference HAL tree and
only initialized USART1 PA9/PA10, ADC1 DMA on DMA1 Channel 1, and TIM6 update
IRQ. It did not initialize motors, LCD, LEDs, relays, I2C, or SPI. The image
was downloaded through the board's CMSIS-DAP/DAPLink probe after installing
`Keil.STM32G4xx_DFP` 2.2.0 in pyOCD.

The COM5 capture after reset and run was:

```text
EFW G431 probe boot
ADC-DMA 0x00000F00
TIMER-IRQ OK
```

SWD readback confirmed the ADC request reached `COMPLETE` with `actual=4`, the
one-shot timer request reached `COMPLETE`, and the UART DMA request reached
`COMPLETE` with `actual=14` for the final report frame. This validates the
G431 UART DMA, ADC DMA, timer IRQ, callback forwarding, and one-active-request
paths on hardware. I2C/SPI remain intentionally disabled until their board
pin multiplexing is confirmed.

### CT117E-M4 LCD and UART Async Boundary Probe

The follow-up temporary ARM GCC probe additionally used the board's 16-bit
8080 LCD bus (`PC0..PC15`) with control pins `PA8`, `PB5`, `PB8`, and `PB9`.
It initialized the display, cleared it, and wrote the static safety message
`EFW LCD TEST`, `LCD BUS OK`, and `NO MOTOR`. The LCD controller ID read back
over the real bus as `0x9325`. SWD readback of the timing report measured:

| Operation | Measured result |
| --- | ---: |
| LCD ID read | `0 ms` at the 1 ms HAL tick resolution |
| LCD initialization | `0x162 ms` = 354 ms |
| Full-screen clear | `0x0D ms` = 13 ms |
| Three text lines | `0x03 ms` = 3 ms |

The same probe exercised the UART1 DMA ownership boundary without touching
the motor path. Results read back from the static request objects were:

- first 256-byte DMA start: `EFW_OK`;
- second simultaneous start: `EFW_ERR_BUSY` (`-12`), request state `ERROR`;
- cancellation of the first request: `EFW_OK`, request state `CANCELED`;
- final report DMA: request state `COMPLETE`, `actual=0x120` (288 bytes);
- error callback path: start `EFW_OK`, request state `ERROR`, result
  `EFW_ERR_IO` (`-6`).

The error result was deliberately injected through the adapter's registered
error-callback forwarding function; it validates the callback/state path, not
an electrical fault on the board. No motor, relay, LED, I2C, or SPI path was
initialized. The DAPLink COM bridge can lose bytes while pyOCD resets the
target, so the SWD request-object readback is the authoritative UART result.

### Repository-Owned G431 Command Target Build

The new target is built from `examples/stm32_g431_cmd_demo/` with:

```bash
make
make size
make release-check
```

The ARM GNU build completed successfully and produced ELF/BIN/HEX/MAP output:

| Image | Flash text | Data | BSS |
| --- | ---: | ---: | ---: |
| `efw_g431_cmd_demo.elf` | `33,684 B` | `28 B` | `8,056 B` |

The linker reports `33,692 B / 128 KiB` Flash and `8,076 B / 32 KiB` RAM. The
release gate intentionally uses the conservative `arm-none-eabi-size` totals:
Flash `text+data = 33,712 B` against a `36,864 B` budget, and RAM
`data+bss = 8,084 B` against an `8,192 B` budget. The image contains the fixed
UART RX SPSC ring plus arrival timestamps, the static TX ring with interrupt
completion/recovery, and explicit producer/consumer DMB ordering,
`console.service` EFW Scheduler task, command shell, ADC DMA, TIM6 one-shot, and
DWT/perf instrumentation with bounded percentile histograms, IWDG feed gating,
RCC reset capture, and a four-entry `.noinit` fault history. The static link has
no unresolved `malloc`/`free`, `calloc`, or `realloc` symbols. The stack,
queue-latency, percentile, IRQ-latency, and watchdog fields are observations;
the free gap between `.bss` and the linker stack top is not a measured stack
margin.

The rebuilt image hashes are:

```text
ELF  c7b8a2ab198e1de0e5a638865a1ace4ded7a9d4de24b0b5e6c4cf3a4114cea2d
BIN  3530d711ac3a991e2344282740e6c41d5b8fc805941a03b52dc35f01fb557b36
HEX  c3d9449c2b853a1992d530f31e9d18f50d4f2ff9519361b60fd716902d17d39a
```

The release image passed the build gates. The board session first used a
separate `LCD_DIAG=1` image so the Scheduler heartbeat and bounded stress task
were observable. The flashed diagnostic stress/watchdog probe used these hashes:

```text
ELF  161aa8a243006890acca95037e5e396a9d8e4c643bfc2fa08938ecb585b488f0
BIN  9bd2fca0e81f4702e7af7754962b503e91f63122b8a6ce33c875c7c8b8c513c1
HEX  784cb19104e4a78953c3cecfc4fa4b6582557d0616cd84fba8f3894337af9cb8
```

SWD symbols in that image were `g_lcd_heartbeat=0x200012c4`,
`g_stress_actual_cycles=0x200012c8`, `g_stress_completed=0x200012cc`,
`g_stress_pending=0x200012cd`, `g_stress_requested_us=0x200012d4`, and
`g_watchdog_active=0x200012d8`. The stress task was triggered through its
bounded test-only state (not through the UART command parser) with
`requested_us=2000` and `pending=1`. SWD then showed
`actual_cycles=0x5303d`, `max_runtime_us=2004`,
`max_runtime_cycles=0x5323a`, `overrun_count=3`, and
`deadline_miss_count=1`; later `pending=0`/`completed=0` after the result
service consumed the completion. The watchdog remained active with
`feed_enabled=1` and its feed counter reached `0xe90c`; the 16-bit heartbeat
advanced from `0x0052` to `0x00ee` during the observation, showing that the
scheduler resumed after the bounded workload.

The current COM5 session did not deliver readable UART bytes through either
the physical DAPLink port or its virtual forwarding ports, so this run does
not prove `stress.cpu` CLI parsing or provide a clean raw transcript. It also
does not replace the earlier, separately recorded slow-command evidence for
ADC/TIM6 completion. The bridge remains a hardware-capture blocker rather than
a reason to treat SWD state injection as UART evidence.

The final ordinary image was then used for the watchdog fault-injection check.
SWD first showed `g_watchdog_active=1`, `feed_enabled=1`, and a growing feed
counter. Clearing the feed gate and waiting `1300 ms` produced a fresh boot
with `reset_flags=0x24000000` (including `RCC_CSR_IWDGRSTF`); the new boot was active
and feeding again, while the fixed `.noinit` history still contained reset and
Scheduler-fault entries. This is hardware reset/recovery evidence, not a claim
that the COM5 UART path is clean.

After the diagnostic capture, the board was restored to the normal safety image
`build/efw_g431_cmd_demo.bin`; SWD comparison reported all `33,712` bytes
matching. The normal image does not include the LCD/LED diagnostic task.
The final normal ELF symbol check showed no `target_stress`, `g_stress`, or
`g_lcd_heartbeat` symbols; it contains the watchdog adapter and only
`HAL_UART_Transmit_IT` among the UART transmit entry points.

For an independent non-returning Scheduler/IWDG check, the target now has a
separate build-only image:

```bash
make -C examples/stm32_g431_cmd_demo watchdog-test
arm-none-eabi-nm -S --defined-only \
  examples/stm32_g431_cmd_demo/build-watchdog-test/efw_g431_watchdog_test.elf | \
  grep -E 'g_watchdog_test_trigger|target_watchdog_test_task'
```

The test image passed its size and undefined-symbol gates (`33,892 B` Flash,
`8,088 B` RAM). `g_watchdog_test_trigger` is a SWD-only volatile trigger;
writing `0x57444754` arms `test.watchdog.nonreturn`, which disables interrupts
and intentionally does not return. The independent IWDG must terminate the
image. No hardware run was performed in this continuation, so this is build
evidence only; the test image has no release hash and must not replace the
ordinary safety image.

`examples/stm32_g431_cmd_demo/release.sha256` is the checked-in image identity
for this toolchain/build profile. `make release-check` validates all three
ELF/BIN/HEX hashes, undefined symbols, and the absence of diagnostic/test-only
symbols; it rejects a changed image until the manifest is intentionally reviewed
and updated.

### Current continuation G431 validation (2026-10-21)

Fresh isolated builds were run with the repository Makefile:

```bash
make BUILD=build-final2-ordinary all undefined-check ordinary-symbol-check
make BUILD=build-final2-lcd LCD_DIAG=1 all
make BUILD=build-final2-watchdog PROJECT=efw_g431_watchdog_test \
  WATCHDOG_TEST=1 all undefined-check watchdog-symbol-check
```

The build-only results are:

| Image | Flash (`text+data`) | RAM (`data+bss`) | Result |
| --- | ---: | ---: | --- |
| ordinary | `34,544 B` | `8,100 B` | size/undefined/ordinary-symbol gates pass |
| `LCD_DIAG=1` | `31,832 B` | `8,004 B` | diagnostic image gates pass |
| `WATCHDOG_TEST=1` | `34,660 B` | `8,104 B` | size/undefined/watchdog-symbol gates pass |

The ordinary ELF has no I2C/SPI/PWM/encoder/one-pulse init symbols and no
LCD/stress/watchdog-test symbols; its UART transmit path contains only the
intended `HAL_UART_Transmit_IT`. The diagnostic and watchdog symbols are present
only in their respective opt-in images. These are compile/link/symbol results,
not electrical or runtime-safety evidence.

The ordinary image hashes are:

```text
ELF  dd0725c9dfc6f0e65da422bef27aed2cafd7851a7f67b14d8f711510859e5e91
BIN  15544127badc9fbda881e448ff8110d251c2da892359d6c6dc3b4f898f5caa2d
HEX  80548e975960c74ab9a800821d3fb7de72a546002da20af66fa991840f2d8073
```

They do not match the three expected digests in the protected
`release.sha256`; the manifest was not modified. Do not flash this newly built
ordinary artifact until the source/manifest identity discrepancy is explicitly
reviewed. `pyocd list` currently reports `No available debug probes are
connected`, so no new G431 flash, SWD readback, watchdog trigger, or UART capture
was possible in this continuation. The older hardware captures above remain
historical evidence for the older image/session and are not relabeled as this
run's result.

The reproducible audit is now available without changing the protected file:

```bash
python3 tools/audit_g431_release.py \
  --json-report .audit/g431-audit.json
```

It builds the ordinary image in an isolated directory and reports a source
fingerprint, expanded flags, compiler version, and artifact comparison. It
returns status `2` for a protected-manifest mismatch. A separate candidate
manifest requires the explicit `--write-candidate` option.

The latest post-LiteTune-separation build-only gates (2026-10-21) are:

| Image | Flash (`text+data`) | RAM (`data+bss`) | Result |
| --- | ---: | ---: | --- |
| ordinary | `34,928 B` | `8,128 B` | size/undefined/ordinary-symbol gates pass |
| `LCD_DIAG=1` | `32,280 B` | `8,032 B` | size/undefined gates pass |
| `WATCHDOG_TEST=1` | `34,980 B` | `8,132 B` | size/undefined/watchdog-symbol gates pass |
| `LITETUNE_DIAG=1` | `55,772 B` | `26,996 B` | separate 64 KiB/30 KiB diagnostic gates pass |

The ordinary image hashes for this source state are ELF
`eeb5193aa5fff481aa66c7a86af71a4c59781b87ecd773a16c206194727bfcbb`, BIN
`ded66edb52143f0c821352174020d9339cf72d95eff665b41755f683164ab62b`, and HEX
`d9e865e1d0af6b157d9203267a270d3029a82263233a7e69c2378755a29c7acd`.
They are not the protected release identity. The LiteTune target is build/link
evidence only and has no release manifest entry.

The target safe-state action now exports `g_efw_g431_safe_state` for SWD
readback and exposes its count, result, TIM6/ADC1/DMA1 register snapshots, and
IRQ-enable bits through ordinary `perf`. These fields remain unobserved on the
board in this continuation because no probe is connected.

### Embedded image release gates

The G431 gate is executable without hardware:

```bash
make -C examples/stm32_g431_cmd_demo release-check
```

The existing F103 Arm Compiler 6 evidence has a separate parser because the
project is Keil-only in this workspace:

```bash
python3 tools/check_f103_release.py
```

It parses the recorded Keil `Program Size` line, applies the `49,152 B` Flash /
`8,192 B` RAM release budgets, and verifies
`examples/zhixianxunji/mishiduobao_f103/MDK-ARM/release.sha256`. The current
recorded AC6 image is `Code=34,514`, `RO-data=846`, `RW-data=20`, `ZI-data=6,516`:
Flash `35,380 B`, RAM `6,536 B`. These are build/release gates only; neither
gate provides F103/G431 board, UART, SWD, electrical-safety, or runtime timing
evidence.

### Repository-Owned G431 HIL Runbook

Run this section only when the programmer/board and a serial capture session are
actually available. The target is the repository image in
`examples/stm32_g431_cmd_demo/`, not one of the historical temporary probes.

The scripted path is:

```bash
python3 tools/g431_hil.py \
  --image examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin \
  --elf examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.elf \
  --readback --port <PORT> --capture .hil/g431.uart.bin \
  --metadata .hil/g431.json
```

Add `--flash` only after the image hash and board identity are reviewed. A
candidate image absent from `release.sha256` additionally requires the explicit
`--allow-unmanifested` acknowledgement. The helper retains raw UART bytes,
records SWD output and optional soak/watchdog steps, and returns `2` when
`pyocd list` reports no probe; it does not synthesize a transcript or readback.

1. Build and inspect the exact image:

   ```bash
   cd /mnt/d/efw_studio/examples/stm32_g431_cmd_demo
   make clean
   make -j2
   make size
   arm-none-eabi-nm -n build/efw_g431_cmd_demo.elf | \
      grep -E 'g_(adc|timer)_request|g_perf|g_rx_(ring|arrival_cycles)|g_shell'
   sha256sum build/efw_g431_cmd_demo.{elf,bin,hex}
   ```

2. Confirm the safe wiring/profile before power-up: USART1 TX is PA9 and RX is
   PA10 at 115200 8-N-1; ADC1 channel 5 is PB14; TIM6 is internal and has no
   external actuator output. Do not attach or enable motor, relay, PWM, I2C, or
   SPI paths for this first pass.

3. Flash only after checking the board identity and power state:

   ```bash
   make flash
   ```

   The Makefile uses `pyocd flash -t stm32g431rbtx build/efw_g431_cmd_demo.bin`.
   Record the pyOCD version, probe serial/board identity, image hash, and reset
   behavior. If the command is adapted for a different probe, record the exact
   command rather than silently changing the target profile.

4. Capture raw UART bytes from reset through the following command sequence;
   keep the complete transcript, including echo and prompts:

   ```text
   help
   hal.list
   adc.read
   adc.read
   timer.arm 1000
   timer.arm 1000
   timer.status
   timer.arm 0
   timer.arm 70000
   perf
   ```

   The first `adc.read` and `timer.arm 1000` should report `PENDING` and then a
   lower-priority `COMPLETE` result. Sending the second request before the
   completion service runs should exercise `EFW_ERR_BUSY` without entering an
   ISR command path. Invalid timer periods should return a bounded range error.
   `hal.list` must show only the registered `uart1`, `adc1`, and `timer6`
    instances. `perf` is observational: record DWT enabled/core frequency,
    command/RX IRQ min/max plus P95/P99 bucket bounds, RX overflow/error counts,
    ADC/timer completion and error counts, IRQ/queue latency fields,
    critical-section maximum/percentiles, ADC/timer completion maxima/percentiles,
    sampled main-stack high-water, and Scheduler console counters.

5. Collect SWD/debugger evidence for the same reset/run, especially the static
   async request objects and performance counters. UART can lose bytes during a
   pyOCD reset; request state/result/actual readback is authoritative for DMA
   completion. Store the readback method and symbol/address mapping alongside
   the UART capture.

6. Busy coverage is available through back-to-back commands. Cancel and injected
   error coverage are not yet a user-facing command contract: do not add an
   unsafe arbitrary cancel/error command merely to make a transcript. The
   repository now provides a separate `WATCHDOG_TEST=1` target image for the
   non-returning Scheduler/IWDG check; keep it out of the normal safety image.
   ADC and Timer `CANCELED`/`ERROR` state transitions still require a separate,
   clearly bounded test hook with explicit ownership and authorization.

7. A valid HIL record must include: date, board/probe identity, image hash,
   wiring/profile, raw UART capture, SWD values, reset count, observed failures,
   and a statement of what was *not* tested. A build-only result or an old
   temporary-probe capture must not be relabeled as repository-target HIL.

### Host Regression and Release Microbenchmark Baseline

On 2026-10-19, the default, Debug, Release, and ASan/UBSan CMake trees each
passed all `19/19` CTest targets. The current 2026-10-21 GCC rerun passes
`29/29` in the non-debug Default/Release/policy/ASan-policy trees and `30/30`
in the Debug tree. Clang Debug/ASan/MSan reruns are blocked before compilation
by the missing `libclang-cpp.so.14`; the Clang TSan tree is separately blocked
by its container runtime abort without producing a race result.
The Host release microbenchmark used only
fixed caller-owned buffers, a Release EFW library, one million to ten million
iterations, and 15 process repetitions. It is a relative x86/WSL baseline,
not an STM32 worst-case execution-time claim:

| Path at configured maximum | Median | P95 |
| --- | ---: | ---: |
| HAL name lookup, 16 entries | 36.57 ns/op | 38.17 ns/op |
| HAL numeric-handle lookup | 3.96 ns/op | 4.54 ns/op |
| Event post + process, 8-slot queue | 15.71 ns per API op | 18.26 ns |
| Mailbox publish + read | 9.14 ns per API op | 10.09 ns |
| SPSC push + pop, 32-slot channel | 6.23 ns per API op | 7.53 ns |
| Scheduler callback dispatch, 16 tasks | 8.27 ns/task | 10.13 ns |
| Async start + immediate complete | 25.94 ns/request | 29.60 ns |

The default static limits used by that run were `16` HALs, `16` Scheduler
tasks, `8` queued events, and `32` bytes per event payload. The existing
boundary tests also verify the next registration/queue operation returns
`EFW_ERR_FULL` rather than overwriting storage. The maximum concurrent Host
stress paths remain bounded: the SPSC run transfers 4,000 messages through a
32-slot channel, the mailbox run publishes 5,000 values, and the Event stress
uses two producers and 2,000 total messages with one consumer.

### STM32F103C8 USART3 Target Check

The existing Keil project now includes the target BSP bridge and EFW aggregate
source with Scheduler enabled. The full project C sources, EFW aggregate, and
STM32 adapter were syntax-checked with the installed `arm-none-eabi-gcc`
Cortex-M3 toolchain using the F103 HAL headers and the project feature flags. A
GNU ARM smoke link using a temporary STM32F103C8 64 KiB Flash/20 KiB RAM linker
script also passed at `42,092` bytes of text and `4,876` bytes of BSS. The Keil
project XML parses successfully; the native Keil final link and board run have
not been performed.

The latest workspace reproduction parsed the project XML and checked all `39` C
translation units, including `generated/efw_runtime.c`, with
`arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -std=c11 -Wall -Wextra -Wpedantic
-Werror -fsyntax-only`. It then linked the same sources plus the CMSIS GCC
startup with a temporary GNU 64-KiB Flash/20-KiB RAM linker under
`/tmp/opencode`. The smoke ELF reports `text=45,836 B`, `data=28 B`,
`bss=6,356 B` (including the linker-reserved 1,028-byte heap/stack section),
or `45,864 B` Flash and `6,384 B` RAM section totals, with no undefined
symbols. ELF SHA-256 is
`cd40e34eb42cce23c42863425c4944cade1dd22fd4f862235d6b472e7facac83`.
This is a reproducible GCC syntax/link smoke result, not the Keil final image,
F103 board evidence, or a runtime safety result.

### GCC Static Analyzer

```bash
gcc -std=c11 -Wall -Wextra -Wpedantic -Werror -fanalyzer \
  -Iefw/include -fsyntax-only efw/src/efw_all.c efw/tests/efw_fuzz_test.c
```

Result: passed with GCC 11. A local Clang 14 toolchain, Clang static analyzer,
`clang-tidy`, Cppcheck, and libFuzzer runtime are now available under
`.tools/`; no system package installation was used.

### Host Fuzz Harness

`efw/tests/efw_fuzz_test.c` runs deterministic xorshift-generated operation
sequences across lifecycle transitions, Scheduler registration/control, Module
bindings, HAL I/O, async request states, dependency edges, invalid handles, and
registry resets. It runs `2048 x 64` steps and is included in the current
twenty-nine non-debug / thirty debug CTest targets. It is a reproducible stress/fuzz harness, not
coverage-guided libFuzzer.

### Local Clang/Cppcheck Toolchain

The verification toolchain is stored under `/mnt/d/efw_studio/.tools`:

- Clang 14, `clang-tidy`, `scan-build`, LLVM symbolizer, sanitizer runtimes, and
  libFuzzer are under `.tools/llvm-14`;
- Cppcheck 2.7 is built locally under `.tools/cppcheck-2.7`, with its data files
  under `.tools/cppcheck-data`.

The prior local Clang Debug baseline and all twenty-nine CTest targets passed.
The post-Registry rerun is blocked before compilation by the missing
`libclang-cpp.so.14`. The prior `scan-build` baseline reported no bugs. The
Cppcheck run checked the EFW source/test set and returned success; it emitted
only review-level style/portability findings (for example variable scope,
const-parameter, known-condition, and duplicate-condition advice), not runtime
or safety blockers. The selected `clang-tidy` analyzer checks only report existing
`clang-analyzer-security.insecureAPI.DeprecatedOrUnsafeBufferHandling` advice
for standard C memory/format functions in Debug sources; these are portability
style advisories, not detected memory errors.

The prior scan-build run used the bundled Clang 14 binary explicitly and
completed with `No bugs found`. The prior Cppcheck run checked `69` files and
returned success, while printing the same style/portability review diagnostics;
those diagnostics are not being treated as runtime or hardware evidence.

### Local Clang ASan/UBSan and MSan

The prior local Clang ASan/UBSan and MSan builds passed all twenty-nine CTest
targets when run with `setarch $(uname -m) -R`; disabling ASLR avoids the WSL
shadow-memory mapping issue. The post-Registry reruns are blocked before
compilation by the missing `libclang-cpp.so.14`. MSan exposed that the C11
`thrd_join` output parameter in
`efw_execution_guard_test.c` must have a sentinel initialization because the
uninstrumented libc wrapper is not understood as initializing the pointed value.

### EFW ThreadSanitizer Attempt

```bash
cmake -S efw -B build/efw-tsan -DCMAKE_BUILD_TYPE=Debug \
  -DCMAKE_C_FLAGS="-fsanitize=thread -fno-omit-frame-pointer" \
  -DCMAKE_EXE_LINKER_FLAGS="-fsanitize=thread"
cmake --build build/efw-tsan --parallel
ctest --test-dir build/efw-tsan --output-on-failure
```

The clean local Clang build completes. Without disabling ASLR, the
ThreadSanitizer runtime aborts with `unexpected memory mapping` before tests
execute. With `setarch $(uname -m) -R`, the current 29-test run reaches `23/29`
before six thread-related tests abort with Clang 14 TSan `DEADLYSIGNAL`/SEGV
failures, without a race report. This remains an environment/runtime limitation;
there is no valid full TSan result yet.

### Existing Studio Checks

```bash
npm run test:backend
npm run test:bridge
npm run test:ui
npm run typecheck
npm run build
```

Results:

- backend: `75/75` passed;
- bridge: `9/9` passed;
- UI: `7/7` passed;
- TypeScript check and production build passed.

The backend run prints Python `ResourceWarning` messages about unclosed files,
but the test suite succeeds. This is a separate cleanup item, not an EFW build
blocker.

## 6. Known Risks and Pending Defects

These are known from the EFW audit. Do not assume the existing API is already a
hard-real-time contract.

- `efw/src/core/scheduler.c` uses an atomic `g_running` guard as the single-writer
  boundary for tick/enumerate and task-table mutation. Registration, unregister,
  pause, resume, time-provider, trace, and fault-owner configuration conflicts
  return `EFW_ERR_NOT_READY` where the API has a status result. Task-table writes now
  also use the platform critical section; `request_release` resolves its handle
  and writes the pending flag under that same section, remaining the only
  runtime concurrent writer.
- Scheduler time semantics are still transitional. `efw_scheduler_tick()` uses
  either an injected absolute time or an accumulated fallback time. Provider
  initialization order, single-sample tick semantics, and uint32 wraparound now
  have focused tests.
- Scheduler records optional deadline misses and budget overruns, has bounded
  skip/fail policies, and escalates `SAFETY` task failures to `FAIL_TICK`.
  Callback failure behavior is explicit and observable through slot statistics;
  the fault owner receives one synchronous event per task execution with any
  applicable callback/budget/deadline flags; trace and fault callback mutation
  is rejected while dispatch is in progress.
- Scheduler release requests are now bounded and handle-based, but the complete
  multi-context/ISR memory model still depends on each target backend's critical
  section and barrier implementation. Pending release reads and writes now use
  those hooks, and scheduler execution/release is frozen in MAINTENANCE and
  SAFE_STOP.
- `efw_topic_publish()` in `efw/src/core/event.c` executes subscriber callbacks
  synchronously. Queue mutation is now bounded and platform-protected, but a
  general MPMC contract is still pending; queue consumer ownership and overflow
  counters are now explicit. Queue mutation/processing/stat inspection rejects
  an uninstalled platform backend, and the separate SPSC channel is available.
- The latest-value mailbox is available as a serialized fixed-storage primitive;
  consumer cursors now have explicit ownership and missed-update accounting; a
  lock-free multi-producer contract still needs to be defined before claiming
  general concurrent-channel support.
- `efw_pool_init_tracked()` provides optional caller-owned allocation-bit tracking
  and rejects tracked double-free in O(1). `efw_pool_init()` intentionally keeps
  the legacy untracked contract; pool mutation is not internally synchronized,
  and maximum bitmap/storage/size-multiplication coverage remains pending.
- Registries use names and linear lookup in compatibility/configuration APIs.
  Numeric handles now cover HAL, COMM, sensor, actuator, algorithm, scheduler,
  module, and state-machine paths. Generated manifests must keep names as the
  persistent source of truth and refresh cached handles when the lifecycle epoch
  changes.
- Module lifecycle and Scheduler execution descriptors remain separate at the
  callback/name boundary, but Scheduler now exposes the shared canonical
  `efw_scheduler_task_descriptor_t` with an embedded
  `efw_scheduler_task_config_t` policy. The old flat task definition and
  registration API remain compatibility wrappers. A Module may borrow a policy
  from `efw_module_ops_t`; passing `NULL` to the bridge registration API selects
  that Module-owned policy, while an explicit policy remains a compatibility
  override. The Module registry keeps each bridge's canonical descriptor in
  static storage and shifts it together with priority-ordered Module slots.
  Module phases are explicit (`REGISTERED -> INITIALIZED -> STARTED -> STOPPED`),
  lifecycle calls are idempotent, and the static poll bridge refuses to run a
  module that has not reached `STARTED`. Each Module-owned bridge retains its
  numeric Scheduler handle, so runtime pause/resume does not repeat a name
  lookup and registry priority insertion cannot invalidate the binding.
  Module-owned bridge handle lookup and validated bridge removal are also
  available; manual Scheduler removal is reconciled as a stale binding on the
  next Module query. A bridge registered before Module start remains paused
   until the Module reaches `STARTED`, and is paused before a normal Module stop.
   Same-epoch `efw_module_registry_init()`/`init_pool()` calls now return
   `EFW_ERR_BUSY` while Modules are registered; a new `efw_init()` epoch may
   still reset the old table safely.
   Once a bridge exists, direct `efw_module_poll*()` returns `EFW_ERR_BUSY` and
  `efw_module_poll_all()` skips that Module; Scheduler is the sole poll owner,
  so a legacy Module pump cannot silently double-execute it. Generated-runtime
  Scheduler pumps use the same owner rule: direct
  `efw_app_generated_tick()` returns `EFW_ERR_BUSY` while its registered pump
  handle is valid.
  A Module-owned fault observer receives lifecycle/poll callback failures with a
  borrowed phase string and cannot change the operation result.
- Module-to-Module dependencies now have explicit `efw_module_add_dependency()`
  and `efw_module_remove_dependency()` APIs. Dependency additions are bounded,
  configuration-only, reject cycles with rollback, and batch Module init/start/
  poll uses a stable topological order; stop uses the reverse order while
  preserving priority for independent Modules.
- `efw/src/hal/hal_adapter_stm32.c` provides synchronous helpers plus UART,
  I2C, SPI, ADC, and one-shot timer async adapters. The adapters keep one
  active borrowed request per peripheral; BSP DMA/channel/IRQ setup remains
  target-owned. The CT117E-M4 G431 smoke image now validates the UART/ADC/timer
  completion paths; I2C/SPI remain intentionally disabled on that board
  profile.
  The F103C8 USART3 example now supplies its DMA initialization, IRQ handlers,
  platform hooks, and callback forwarding; other targets still need their own
  BSP integration.
 - The repository G431 command image now has build/size/link evidence and a
   target-visible non-blocking TX queue: command/prompt/result output uses a
   static `1536` byte ring and interrupt-driven HAL transmission, with queue
   overflow and HAL error counters exposed through `perf`. The generic
   `efw_hal_uart_send()` helper remains synchronous, so this is not yet a
   universal UART adapter guarantee. The image's normal commands cover UART,
   ADC/TIM6 start/busy/status/complete paths; bounded target instrumentation
    now exposes WCET, P95/P99, queue/IRQ latency, ADC error count, and main-stack
    high-water fields, and the target now exposes IWDG active/reset/feed state
    plus bounded fault history. The diagnostic image also has bounded
    ADC/TIM6 cancel/error and TX-burst commands; their UART execution evidence
    remains pending HIL. The normal TIM6 base-timer IRQ has no separate hardware
    error source. Its backend now has concrete ADC/TIM6 safe-state quiescing and a
    bounded IWDG trip path; SWD has proven watchdog feed, IWDG reset flags, and
    `.noinit` history retention. The older temporary G431 probe is separate
    evidence and must not be conflated with this image.
- LiteTune integration keeps ordinary monitor points read-only and now supports
  explicitly registered writable parameters. `PARAM_SET` validates fixed-size
  values against registered bounds into static staging; `sync_all` commits only
  from a non-ISR `RUNNING` safe cycle under the platform critical boundary.
  The compatibility `register_all` hook reports the current descriptor count
  after init, while both compatibility hooks return `EFW_ERR_UNSUPPORTED`
  before a successful adapter init. This remains a control/debug path, never a
  hard-real-time dependency.
- Boundary coverage now includes lifecycle transitions, platform hooks, registry
  capacity/duplicates, queue overflow, scheduler time initialization, time
  wraparound, numeric handle invalidation, Scheduler writer rejection during an
  in-flight callback, Scheduler enumeration/re-entry, Module/State Machine
  enumeration mutation rejection, explicit ISR task-context rejection, stale
  epoch invalidation, the Module stop/bridge interlock, a real Host SPSC
  producer/consumer FIFO run, and Event queue multi-producer/single-consumer
  ownership. Boundary tests for pools, state machines, and broader ownership
  rules are now covered for handle paths; broader ownership rules remain open,
  while custom-pool handle limits are covered by `efw_registry_contract_test`.
- HAL, COMM, Algorithm, and State Machine unregister now query the shared static
  dependency graph and reject dependent references with `EFW_ERR_BUSY`;
  Sensor/Actuator edges are removed on unregister with rollback if the graph is
  full during registration.
- `efw_registry_contract_test` now provides the unified registry contract matrix:
  external pool commit/rollback, same-epoch reset protection, dependency-conflict
  rollback, enumeration mutation rejection, cross-epoch handle invalidation, and
  State Machine failed-init context/guard rollback.

## 7. Next Agent: Execute the Long-Running Mission

The prior agent completed the first foundation pass. The next agent owns the
continuation loop described in section 0: optimize the deterministic EFW core,
prove each contract on Host, and validate the safe STM32G431 target whenever the
board/programmer is available. Do not restart Studio work, add an RTOS, or widen
the G431 peripheral scope merely because a test is inconvenient.

### Ordered work queue

Work in this order unless a newly discovered safety defect requires an earlier
stop:

0. **Control-plane liveness.** Keep the G431 static TX queue bounded and
   observable, finish a clean UART capture, and continue target regression of
   the now-generalized async UART ownership/backpressure contract. The
   Host-only LiteTune framing/parser and version/CRC/replay/error-code tests
   now exist in `efw_studio/litetune.py`; do not replace the human-readable
   CLI with ASCII hex or connect this binary path to G431 yet.
1. **Descriptor and execution ownership.** Audit the canonical
   `efw_scheduler_task_descriptor_t` bridge across Module, Scheduler, App Runtime,
   and generated runtime. The Host suite now covers repeated registration,
   duplicate generated-runtime pumps, direct-vs-Scheduler polling, stale manual
   unregister, `efw_init()` epoch reset, priority reordering, stop failure, and
   descriptor/buffer lifetime; the generated manifest wrapper/descriptor and
   stale manual-unregister cases are covered by the stack-local registration
   regression. Same-epoch populated Module-registry reset is also rejected by
   regression. Module poll dispatch is now non-reentrant as well.
   The invariant is one task and one execution owner; no hidden second loop.
2. **Scheduler semantics.** The Host contract now covers absolute release
   anchors, at-most-once execution per tick, bounded pending flags,
   missed-release accounting, no catch-up loop, exact deadline/budget policy,
   callback-failure policy, reentrancy protection, deterministic wraparound,
   jitter, and optional platform cycle-counter sampling. The G431 target now
   has bounded WCET/P95/P99, queue-latency, IRQ-latency input, critical-section,
   and stack sample interfaces; measured claims still require DWT/HIL data, not
   Host nanoseconds.
3. **Event/Channel/Mailbox/Pool contracts.** Host boundary/long-run coverage now
    includes producer/consumer ownership, memory ordering, wraparound, overflow,
    sequence loss, external-buffer lifetime, tracked-pool bitmap boundaries,
    invalid pointers, double-free, failed reinitialization, and saturating stats.
    Keep Event MPSC, Channel SPSC, and Mailbox latest-value; do not silently turn
    any into MPMC. Remaining work is target timing/ISR evidence. Run TSan where a
    supported runtime exists and keep the current WSL limitation documented otherwise.
 4. **Platform fault policy.** The first backend-owned safe-state actions,
    Scheduler/Module/App routes, Host action-failure tests, and G431 IWDG
     feed-gate/reset-history proof are complete. The independent non-returning-task
     image now has build evidence; remaining work is its board trigger/reset run
     and other backend watchdog configuration.
    Keep observation callbacks synchronous and bounded; do not let a diagnostic
    or LiteTune path become a hard-real-time dependency.
5. **G431 repository-target HIL.** Use the runbook above to flash the current
   image and capture UART/SWD evidence. Measure DWT command/IRQ/critical/ADC/TIM6
   paths, stack high-water, queue latency, and request reuse. Add safe test-only
   hooks for ADC/Timer cancel/error only after their ownership is explicit. Do
   not claim the old temporary probe as validation of the current command image.
6. **Only then broaden target/BSP coverage.** Add I2C/SPI or another board only
   after pinmux/jumper ownership is confirmed and the G431 first-pass evidence is
   reproducible. Keep each target change separate from a core architecture
   change where possible.

### Per-change exit checklist

- Focused regression reproduces the intended contract and passes.
- Default, Debug, Release/NDEBUG, and ASan/UBSan Host CTest remain green.
- Aggregate `efw_all.c`, relevant feature-flag builds, and `-Werror` syntax checks
  pass; no new dynamic allocation enters the image.
- If target-visible code changed: the target `release-check` (or the F103
  release parser), undefined-symbol check, and (when hardware exists) the G431
  HIL runbook are complete.
- Documentation states what was measured, what was only compiled, and what is
  still blocked. No unsupported WCET, stack, electrical, or safety claim is made.

### Optimization backlog

- Scheduler: reduce bounded overhead only after release/deadline/reentrancy tests
  pin behavior; keep the Host concurrent-table stress coverage stable.
- Registries: unify duplicate/pool/enumeration/rollback behavior and broaden
  dependency/lifetime tests without weakening `EFW_ERR_BUSY` protections.
- Channels: complete wraparound/overflow audits and document why no generic MPMC
  contract exists; preserve SPSC/Event ownership distinctions.
- Pool and buffers: extend tracked bitmap tests to maximum counts and storage
  boundaries; keep legacy untracked mode explicitly caller-owned.
- Module/runtime: keep the completed Scheduler/Module/App fault-owner routes
  bounded and separate from diagnostic callbacks. The first F103/G431
   safe-state hooks now exist; G431 watchdog configuration, fault-history
   traceability, and target action readback are covered by the current SWD run,
   while other backends remain pending.
- Platform/I/O: wire I2C/SPI/ADC/timer completion helpers only into BSPs whose
  DMA/IRQ/pinmux setup is verified; keep blocking helpers out of RT paths.
- Debug/configuration: keep LiteTune and diagnostics outside deterministic
  execution; require explicit writable registration, static staging, bounds
  validation, and a non-ISR RUNNING safe-cycle commit owner for every writable
  parameter. The G431 command image still leaves this adapter disabled.
- Verification: obtain a supported TSan run, retain MSan/scan-build/cppcheck
  coverage, and keep the checked-in F103/G431 ROM/RAM and image-hash gates
  current.

## 8. Acceptance Criteria for the Next Change

The next agent must keep all of these passing for a core change:

```bash
cmake -S efw -B build/efw -DCMAKE_BUILD_TYPE=Debug
cmake --build build/efw --parallel
ctest --test-dir build/efw --output-on-failure
cmake -S efw -B build/efw-debug -DEFW_ENABLE_DEBUG_BUILD=ON
cmake --build build/efw-debug --parallel
ctest --test-dir build/efw-debug --output-on-failure
gcc -std=c11 -Wall -Wextra -Wpedantic -fsyntax-only -Iefw/include efw/src/efw_all.c
cmake -S efw -B build/efw-minimal -DEFW_BUILD_TESTS=OFF \
  -DCMAKE_C_FLAGS="-DEFW_ENABLE_HAL=0 -DEFW_ENABLE_COMM=0 -DEFW_ENABLE_MODULE=0 -DEFW_ENABLE_SENSOR=0 -DEFW_ENABLE_ACTUATOR=0 -DEFW_ENABLE_ALGORITHM=0 -DEFW_ENABLE_STATE_MACHINE=0 -DEFW_ENABLE_EVENT=0 -DEFW_ENABLE_SCHEDULER=0"
cmake --build build/efw-minimal --parallel
npm run test:backend
npm run test:bridge
npm run test:ui
npm run typecheck
npm run build
```

For any target-visible change, also run:

```bash
make -C examples/stm32_g431_cmd_demo -j2
make -C examples/stm32_g431_cmd_demo size
if arm-none-eabi-nm -u examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.elf \
    | grep -E 'malloc|free|calloc|realloc'; then
  echo "unexpected dynamic-allocation symbol"
  exit 1
fi
```

If a board session exists, complete the G431 HIL runbook in section 5; if it
does not, record the blocker and do not call the target validated. Do not modify
Studio runtime generation or add a target-specific backend until the relevant
lifecycle/platform change has Host tests.

## 9. Important Files

- `docs/EFW_FOUNDATION.md`: foundation architecture and roadmap.
- `docs/EFW_HANDOFF.md`: this handoff document.
- `efw/include/efw/efw.h`: public aggregate EFW API.
- `efw/include/efw/core/common.h`: public status/types header; now includes
  `<stdbool.h>`.
- `efw/include/efw/core/dependency.h` and `efw/src/core/dependency.c`: bounded
  borrowed-name dependency graph used by registry unregister checks.
- `efw/include/efw/core/handle.h`: generation-checked static numeric handle support.
- `efw/include/efw/core/mailbox.h`: fixed-storage latest-value channel contract.
- `efw/include/efw/core/channel.h`: fixed-storage lock-free SPSC channel contract.
- `efw/include/efw/core/pool.h`: fixed-block pool plus optional tracked allocation
  bitmap contract.
- `efw/include/efw/core/lifecycle.h`: runtime lifecycle state and mutation guard.
- `efw/include/efw/platform/platform.h`: platform backend contract.
- `efw/include/efw/platform/host.h`: deterministic Host backend controls.
- `efw/include/efw/core/config.h`: module and capacity configuration.
- `efw/include/efw/core/scheduler.h`: current scheduler API.
- `efw/src/core/scheduler.c`: current cooperative scheduler implementation.
- `efw/include/efw/hal/async.h` and `efw/src/hal/async.c`: platform-neutral
  asynchronous HAL request contract.
- `efw/include/efw/hal/hal_adapter.h` and `efw/src/hal/hal_adapter_stm32.c`:
  STM32 HAL wrappers and UART DMA async adapter.
- `examples/zhixianxunji/mishiduobao_f103/Core/Src/efw_stm32_bsp.c` and
  `efw_stm32_platform.c`: F103C8 USART3 registration and platform hooks.
- `efw/include/efw/module/module.h` and `efw/src/module/module_registry.c`:
  Module lifecycle API, state contract, canonical Scheduler poll bridge, and
  single-execution-owner enforcement.
- `efw/include/efw/app/runtime.h` and `efw/src/app/runtime.c`: App/generated
  runtime boundary and Scheduler-owned generated pump protection.
- `efw/include/efw/core/event.h`: current topic/event API.
- `efw/src/core/event.c`: current synchronous topic and fixed event queue.
- `efw/src/core/init.c`: subsystem initialization order.
- `efw/src/efw_all.c`: aggregate embedded/Keil compile path.
- `efw/CMakeLists.txt`: independent Host/library build.
- `efw/tests/efw_smoke_test.c`: current baseline test.
- `efw/tests/efw_lifecycle_test.c`: lifecycle transition and freeze tests.
- `efw/tests/efw_platform_test.c`: Host platform contract tests.
- `efw/tests/efw_boundary_test.c`: scheduler, event, registry, and name boundary tests.
- `efw/tests/efw_handle_test.c`: numeric handle lifecycle and runtime-path tests.
- `efw/tests/efw_module_state_handle_test.c`: Module and State Machine handle tests.
- `efw/tests/efw_mailbox_test.c`: latest-value, metadata, overwrite, ISR, and
  per-consumer cursor tests.
- `efw/tests/efw_spsc_channel_test.c`: FIFO, capacity, statistics, and ISR tests.
- `efw/tests/efw_host_concurrency_test.c`: Host critical-section nesting and
  multi-threaded contention test.
- `efw/tests/efw_dependency_test.c`: HAL/COMM dependent unregister and stale
  handle tests.
- `efw/tests/efw_mailbox_concurrency_test.c`: one-publisher/one-reader mailbox
  consistency test.
- `efw/tests/efw_async_hal_test.c`: async HAL completion, error, reuse, and
  SAFE_STOP cancellation test.
- `efw/tests/efw_stm32_uart_adapter_test.c` and
  `efw/tests/efw_stm32_hal_fake.h`: Fake HAL coverage for STM32 UART/I2C/SPI/
  ADC/timer async start, busy, completion, error, cancel, and timeout
  accounting.
- `efw/tests/efw_fuzz_test.c`: deterministic Host fuzz/stress sequences for
  lifecycle, Scheduler, Module, HAL, async, dependency, and handle boundaries.
- `efw/tests/efw_generated_runtime_test.c`: generated-runtime lifecycle and
  duplicate-pump ownership tests.
- `examples/stm32_g431_cmd_demo/`: repository-owned safe UART/ADC/TIM6/DWT
  command target; `Makefile` builds/flashes it and `Core/Src/main.c` owns the
  command handlers, fixed RX ring, console task, and target callbacks.
- `efw_studio/project.py`: Studio generator and current separate runtime path.
- `component_registry.json`: Studio component contracts.
- `examples/zhixianxunji/mishiduobao_f103/`: STM32 generated example.

## 10. Repository Note

The workspace currently has no useful committed baseline; `git status` shows
most project files as untracked. Do not use `git reset --hard`, `git checkout --`,
or broad cleanup commands. Inspect the actual files and preserve existing work.
The CMake output under `build/` is ignored and may be regenerated freely.
