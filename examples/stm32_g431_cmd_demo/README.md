# STM32G431 EFW command-console target

This is the repository-owned, hand-maintained CubeMX-shaped target used for the
safe CT117E-M4 validation path. It deliberately has no `generated/` directory:
the BSP owns the integration boundary and generated Studio runtime is not
modified by this target.

## Enabled hardware

- `USART1`, 115200 8-N-1, TX `PA9`, RX `PA10`.
- `ADC1`, one safe analog input `PB14 / ADC1_IN5`, one-shot DMA into a caller-owned
  `uint32_t` sample buffer.
- `TIM6`, internal one-shot timer. `timer.arm <microseconds>` accepts 1..65536.
- DWT `CYCCNT` and bounded counters/histograms exposed by `perf`.
- IWDG with a nominal 1-second timeout; reset flags and a fixed four-entry
  `.noinit` fault history are exposed through `perf`.

No motor, relay, PWM, I2C, SPI, LCD, or other hazardous output is initialized.

## Build

From this directory:

```sh
make
make size
make release-check
```

The build produces `build/efw_g431_cmd_demo.{elf,bin,hex,map}`. It requires an
ARM GNU toolchain with the `arm-none-eabi-*` commands. `release-check` applies
the checked-in Flash/RAM budgets, verifies there are no unresolved ARM symbols,
and checks the checked-in SHA-256 manifest in `release.sha256`.

For a source/build/hash audit without touching the protected manifest, run from
the repository root:

```sh
python3 tools/audit_g431_release.py --json-report .audit/g431-audit.json
```

The tool builds in an isolated directory, reports the source fingerprint,
expanded flags, toolchain, and artifact hashes, and returns status `2` when the
fresh image does not match `release.sha256`. A candidate manifest can only be
written to a separate path with the explicit `--write-candidate` option.

## Console path

RX is received one byte at a time by `USART1_IRQHandler` and placed into a
fixed SPSC ring. The `console.service` EFW Scheduler task drains a bounded
chunk from that ring and calls `efw_cmd_feed()` outside interrupt context.
Command output is copied into a static `1536`-byte TX ring and transmitted by
`HAL_UART_Transmit_IT()`. The command writer never retains a temporary buffer
pointer; if the TX ring is full it returns `EFW_ERR_BUSY` rather than blocking
the Scheduler. This non-blocking behavior is specific to this G431 target
adapter; the generic synchronous HAL helper remains available elsewhere.

Available commands:

```text
help
status
hal.list
adc.read
timer.arm <microseconds>
timer.status
perf
echo <text>
```

`adc.read` and `timer.arm` return `PENDING`; completion is reported by the
console service task. ADC DMA completion/error and TIM6 completion callbacks
only forward bounded request state from IRQ context. The normal TIM6 base-timer
image has no separate hardware error IRQ source; diagnostic-only error/cancel
commands are listed below and are not present in the ordinary image.

`perf` reports command/IRQ/critical-section/ADC/timer WCET observations,
ADC/timer error counts, bounded P95/P99 histogram upper bounds, UART-ring queue latency,
TX queue depth/overflow/error counters, and sampled main-stack high-water usage.
It also reports IWDG active/reset/feed state and the latest Scheduler fault
summary. The main loop feeds IWDG only after a complete successful Scheduler
tick; a failed/non-returning cycle therefore cannot silently keep the watchdog
alive.
UART IRQ latency has a separate input API for a BSP-provided
hardware event timestamp; it remains zero in this demo because the current UART
callback has no independent peripheral timestamp. Stack samples cover the main
context and do not replace an IRQ-stack measurement.

`perf` also reports the last target safe-state action and the readback snapshot
of `TIM6->CR1`, `ADC1->CR`, `DMA1_Channel1->CCR`, and both IRQ enable bits.
The exported `g_efw_g431_safe_state` object is suitable for SWD readback; a
build/link symbol is not evidence that the safe-state action ran on hardware.

## Separate LiteTune diagnostic image

LiteTune is not compiled into the ordinary ASCII-console image. Build its
isolated UART-binary diagnostic target with:

```sh
make litetune-test
```

This target uses a static asynchronous TX buffer, forwards RX bytes from the
UART ISR without parsing there, and performs `sync_all()` before bounded
telemetry work in the application safe cycle. It registers only the bounded
writable `litetune.report_period_ms` parameter; the ordinary `release.sha256`
manifest does not cover this image, and the build result is not hardware
evidence.

## Hardware validation order

1. Flash/reset over SWD and confirm the `efw> ` prompt.
2. Run `help`, `status`, `hal.list`, and `perf`.
3. Run `adc.read` with the safe ADC pin connected only to a known safe signal.
4. Run `timer.arm 1000` and inspect `timer.status`/completion output.
5. Record UART capture, SWD readback, image size, and `perf` output in
    `docs/EFW_HANDOFF.md`.

The repeatable capture/flash/readback helper is `tools/g431_hil.py`. It refuses
to flash an image absent from the protected manifest unless
`--allow-unmanifested` is supplied explicitly, stores raw UART bytes, and
writes JSON metadata. It exits with status `2` when `pyocd list` finds no probe;
that result must remain a hardware blocker, not be converted into a pass.

The target does not claim a hardware result until this sequence is run on the
board. `perf` cycle values are target observations and must not be replaced by
Host benchmark numbers; histogram percentiles are conservative bucket bounds,
not exact order statistics.

## Optional LCD/LED scheduler diagnostic

The CT117E-M4-only diagnostic image can be built separately with:

```sh
make BUILD=build-lcd-diag LCD_DIAG=1 all
```

It initializes the 8080 LCD (`PC0..PC15`, `PA8`, `PB5`, `PB8`, `PB9`) and the
latched LED path (`PD2`, `PC8..PC15`), then registers `lcd.heartbeat` as a
250-ms EFW Scheduler task. The LCD marker moves and the LEDs run as a visible
heartbeat. This image is diagnostic-only and is not the release image or its
checked-in hash manifest.

The same diagnostic image also exposes the bounded, test-only command:

```text
stress.cpu <microseconds>
```

The accepted range is `1..5000 us`. It schedules one bounded CPU workload with
a `500 us` budget and `1 ms` deadline, then reports a completion result through
the normal console service. `perf` exposes the task's run, overrun, deadline,
and maximum-runtime counters. The task is absent from the ordinary safety
image; it does not initialize or drive any additional peripheral. A direct SWD
state trigger can validate the scheduler path when the UART bridge is unusable,
but that does not count as CLI parsing evidence.

The diagnostic image also exposes `diag.adc.cancel`, `diag.adc.error`,
`diag.timer.cancel`, and `diag.timer.error`. Each acts only on an already
pending ADC/TIM6 request and is bounded; the error commands stop the safe
peripheral before forwarding a synthetic adapter error. Repeating `adc.read` or
`timer.arm` while pending covers the ordinary `EFW_ERR_BUSY` boundary. Finally,
`diag.tx.burst <1..1535>` writes a bounded marker burst through the same TX ring
and is expected to exercise backpressure when the queue is full. These commands
are absent from the ordinary image.

## Independent watchdog task image

The intentionally non-returning Scheduler test is not part of either the
ordinary or LCD diagnostic image. Build it separately:

```sh
make watchdog-test
```

The image exports `g_watchdog_test_trigger` and the magic value
`0x57444754`. Write that value through SWD after boot; the next scheduler tick
enters `test.watchdog.nonreturn`, disables interrupts, and does not return.
The IWDG is the bounded termination mechanism. After reset, inspect
`watchdog.reset_flags`/`perf` and confirm `RCC_CSR_IWDGRSTF` plus a fresh feed
sequence. This image has no release hash and must never be flashed as the
ordinary safety image.
