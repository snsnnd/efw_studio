"""Host-only HIL tests. All probe, subprocess, clock and UART I/O is mocked."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "g431_hil.py"
SPEC = importlib.util.spec_from_file_location("g431_hil", SCRIPT)
hil = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hil)


def perf(**overrides: int) -> bytes:
    fields = {
        "adc.complete": 1, "adc.error": 0, "timer.complete": 1, "timer.error": 0,
        "rx.overflow": 0, "rx.error": 0, "tx.overflow": 0, "tx.error": 0,
        "watchdog.active": 1, "watchdog.reset_flags": 0, "watchdog.feed_count": 20,
        "fault.last_flags": 0, "fault.last_status": 0, "safe.count": 0, "safe.last_status": 0,
        "scheduler.run_count": 10,
    }
    fields.update(overrides)
    # End marker must be last, just as in the ordinary firmware.
    fields["scheduler.deadline_miss"] = overrides.get("scheduler.deadline_miss", 0)
    return ("dwt=1 core_hz=170000000\r\n" + "".join(f"{k}={v}\r\n" for k, v in fields.items()) + "efw> ").encode()


ADC = b"adc.read PENDING\r\nefw> adc.result state=COMPLETE sample=1234 actual=4\r\n"
TIMER = (b"timer.arm PENDING us=1000\r\nefw> timer.result state=COMPLETE period_us=1000 actual=0\r\n"
         b"timer6 state=COMPLETE period_us=1000 result=0\r\nefw> ")
POSITIVE = b"efw> " + ADC + TIMER + perf()


def passed(checks: list[dict]) -> bool:
    return all(check["passed"] for check in checks)


class CaptureTests(unittest.TestCase):
    def test_default_perf_is_last(self) -> None:
        self.assertEqual(hil.DEFAULT_COMMANDS[-1], "perf")
        self.assertLess(hil.DEFAULT_COMMANDS.index("timer.status"), hil.DEFAULT_COMMANDS.index("perf"))

    def test_complete_capture_proves_positive(self) -> None:
        parsed = hil.parse_capture(POSITIVE)
        self.assertTrue(passed(hil.positive_assertions(parsed)))
        self.assertEqual(parsed["sha256"], hashlib.sha256(POSITIVE).hexdigest())
        self.assertEqual(len(parsed["events"]), 5)

    def test_late_async_lines_are_parsed_across_command_windows(self) -> None:
        chunks = [b"efw> adc.read PEND", b"ING\r\nefw> timer.arm PENDING us=1000\r\n",
                  b"efw> adc.result state=COMPLETE sample=0 actual=4\r\n",
                  b"timer.result state=COMPLETE period_us=1000 actual=0\r\n",
                  b"timer6 state=COMPLETE period_us=1000 result=0\r\nefw> ", perf()]
        self.assertTrue(passed(hil.positive_assertions(hil.parse_capture(b"".join(chunks)))) )

    def test_missing_or_bad_evidence_fails_closed(self) -> None:
        captures = {
            "prompt only": b"efw> ",
            "perf only": perf(),
            "missing adc result": POSITIVE.replace(b"adc.result state=COMPLETE sample=1234 actual=4\r\n", b""),
            "adc error": POSITIVE.replace(b"adc.result state=COMPLETE", b"adc.result state=ERROR"),
            "adc canceled": POSITIVE.replace(b"adc.result state=COMPLETE", b"adc.result state=CANCELED"),
            "adc actual": POSITIVE.replace(b"sample=1234 actual=4", b"sample=1234 actual=0"),
            "adc range": POSITIVE.replace(b"sample=1234", b"sample=4096"),
            "timer error": POSITIVE.replace(b"timer.result state=COMPLETE", b"timer.result state=ERROR"),
            "timer mismatch": POSITIVE.replace(b"timer6 state=COMPLETE period_us=1000", b"timer6 state=COMPLETE period_us=2000"),
            "status pending": POSITIVE.replace(b"timer6 state=COMPLETE", b"timer6 state=PENDING"),
            "status failure": POSITIVE.replace(b"result=0\r\n", b"result=-1\r\n"),
            "unsafe period": POSITIVE.replace(b"1000", b"70000"),
            "duplicate adc": POSITIVE + ADC,
            "malformed adc": POSITIVE.replace(b"actual=4\r\n", b"actual=wrong\r\n"),
            "command error": POSITIVE + b"error: -1\r\n",
            "binary garbage": POSITIVE + b"\xff\r\n",
            "control byte": POSITIVE + b"\x00\r\n",
            "truncated tail": POSITIVE + b"dwt=1 core_hz=170000000\r\nadc.complete=1",
            "missing final prompt": POSITIVE[:-5],
            "malformed trailing frame": POSITIVE + b"dwt=bad core_hz=170000000\r\nadc.complete=1\r\nefw> ",
            "orphan perf field": POSITIVE + b"adc.complete=1\r\nefw> ",
            "oversized field": POSITIVE.replace(b"adc.complete=1", b"adc.complete=" + b"9" * 5000),
            "out of range field": POSITIVE.replace(b"adc.complete=1", b"adc.complete=4294967296"),
            "duplicate perf field": POSITIVE.replace(b"adc.complete=1\r\n", b"adc.complete=1\r\nadc.complete=1\r\n"),
            "malformed perf field": POSITIVE.replace(b"adc.complete=1", b"adc.complete=bad"),
            "perf before async": b"efw> " + perf() + ADC + TIMER,
            "unpaired completion": b"efw> " + ADC.split(b"efw> ")[1] + TIMER + perf(),
        }
        for name, raw in captures.items():
            with self.subTest(name=name):
                self.assertFalse(passed(hil.positive_assertions(hil.parse_capture(raw))))

    def test_missing_and_unhealthy_counters_fail_closed(self) -> None:
        for key in ("adc.complete", "timer.complete", "watchdog.active", "watchdog.feed_count", "scheduler.run_count"):
            with self.subTest(key=key):
                self.assertFalse(passed(hil.positive_assertions(hil.parse_capture(b"efw> " + ADC + TIMER + perf(**{key: 0})))) )
        for key in ("adc.error", "timer.error", "rx.overflow", "rx.error", "tx.overflow", "tx.error",
                    "fault.last_flags", "fault.last_status", "safe.count", "safe.last_status", "scheduler.deadline_miss"):
            with self.subTest(key=key):
                self.assertFalse(passed(hil.positive_assertions(hil.parse_capture(b"efw> " + ADC + TIMER + perf(**{key: 1})))) )
                missing = POSITIVE.replace(f"{key}=0\r\n".encode(), b"")
                self.assertFalse(passed(hil.positive_assertions(hil.parse_capture(missing)) ))
        self.assertFalse(passed(hil.positive_assertions(hil.parse_capture(
            b"efw> " + ADC + TIMER + perf(**{"watchdog.reset_flags": hil.IWDGRSTF}) + perf()))))

    def test_last_incomplete_perf_cannot_reuse_earlier_frame(self) -> None:
        parsed = hil.parse_capture(POSITIVE + b"dwt=1 core_hz=170000000\r\nadc.complete=1\r\nefw> ")
        self.assertTrue(parsed["perf"][0]["complete"])
        self.assertFalse(parsed["perf"][-1]["complete"])
        self.assertFalse(passed(hil.positive_assertions(parsed)))

    def test_watchdog_requires_clear_to_set_evidence(self) -> None:
        clear = hil.parse_capture(perf())
        reset = hil.parse_capture(perf(**{"watchdog.reset_flags": hil.IWDGRSTF | (1 << 26)}))
        self.assertTrue(passed(hil.watchdog_assertions(clear, "pre")))
        self.assertTrue(passed(hil.watchdog_assertions(reset, "post")))
        self.assertFalse(passed(hil.watchdog_assertions(reset, "pre")))
        self.assertFalse(passed(hil.watchdog_assertions(clear, "post")))
        for raw in (b"efw> ", perf().replace(b"watchdog.reset_flags=0\r\n", b""), perf()[:-5]):
            self.assertFalse(passed(hil.watchdog_assertions(hil.parse_capture(raw), "post")))


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.image = self.root / "firmware.bin"
        self.elf = self.root / "firmware.elf"
        self.image.write_bytes(b"candidate firmware")
        self.elf.write_bytes(b"fake elf")
        self.manifest = self.root / "protected.sha256"
        self.manifest.write_text("0" * 64 + "  firmware.bin\n", encoding="ascii")
        self.metadata = self.root / "record.json"
        self.capture = self.root / "capture.bin"
        self.base = ["g431_hil.py", "--root", str(self.root), "--image", str(self.image),
                     "--manifest", str(self.manifest), "--metadata", str(self.metadata), "--capture", str(self.capture)]
        self.calls: list[list[str]] = []
        self.swd_calls: list[tuple[str, ...]] = []
        self.serial_port = Mock()
        self.serial_port.__enter__ = Mock(return_value=self.serial_port)
        self.serial_port.__exit__ = Mock(return_value=False)
        self.serial_factory = Mock(return_value=self.serial_port)
        self.symbol = Mock(return_value=None)
        self.windows: list[bytes] = []
        self.post_flags = hil.IWDGRSTF
        self.triggered = False
        self.pre_flags = 0
        self.pair_bytes = self.image.read_bytes()
        self.timeout_command: str | None = None

    def fake_run(self, command: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess:
        self.calls.append(command)
        if self.timeout_command and self.timeout_command in command:
            raise subprocess.TimeoutExpired(command, timeout, output=b"partial command output")
        if command[0] == "arm-none-eabi-objcopy":
            Path(command[-1]).write_bytes(self.pair_bytes)
        if "list" in command:
            return subprocess.CompletedProcess(
                command, 0,
                "  #   Probe/Board   Unique ID   Target\n"
                "-------------------------------------------\n"
                "  0   MockBoard     MOCK-UID    n/a\n",
            )
        return subprocess.CompletedProcess(command, 0, "Mock probe 123\n")

    def fake_swd(self, cwd: Path, target: str, *arguments: str, timeout: float,
                 probe_id: str | None = None) -> tuple[int, str]:
        self.swd_calls.append(arguments)
        if arguments[0] == "write32":
            self.triggered = True
        return 0, "mock SWD output"

    def fake_read(self, serial_port: object, raw: object, seconds: float) -> bytes:
        data = self.windows.pop(0) if self.windows else b"efw> "
        raw.write(data)
        raw.flush()
        return data

    def fake_send(self, serial_port: object, raw: object, command: str, seconds: float) -> int:
        data = {"adc.read": ADC, "timer.arm 1000": TIMER.split(b"timer6 state=")[0],
                "timer.status": b"timer6 state=COMPLETE period_us=1000 result=0\r\nefw> "}.get(command, b"efw> ")
        if command == "perf":
            data = perf(**{"watchdog.reset_flags": self.post_flags if self.triggered else self.pre_flags})
        raw.write(data)
        raw.flush()
        return len(data)

    def invoke(self, *arguments: str, read=None, send=None) -> tuple[int, dict]:
        before = self.manifest.read_bytes()
        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", self.base + list(arguments)))
            stack.enter_context(patch.object(hil, "run", side_effect=self.fake_run))
            stack.enter_context(patch.object(hil, "pyocd", side_effect=self.fake_swd))
            stack.enter_context(patch.object(hil, "symbol_address", self.symbol))
            stack.enter_context(patch.object(hil.shutil, "which", return_value="mock-pyocd"))
            stack.enter_context(patch.object(hil, "read_window", side_effect=read or self.fake_read))
            stack.enter_context(patch.object(hil, "send_uart_command", side_effect=send or self.fake_send))
            stack.enter_context(patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=self.serial_factory)}))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(io.StringIO()))
            code = hil.main()
        self.assertEqual(self.manifest.read_bytes(), before)
        return code, json.loads(self.metadata.read_text())

    def watchdog_args(self) -> list[str]:
        self.symbol.return_value = 0x20000100
        return ["--watchdog-test", "--watchdog-elf", str(self.elf), "--allow-watchdog-reset",
                "--flash", "--allow-unmanifested", "--port", "MOCK"]

    def test_cli_rejects_unsafe_modes_before_any_external_calls(self) -> None:
        cases = [
            ["--assert-positive"], ["--assert-positive", "--port", "MOCK", "--no-prompt-check"],
            ["--assert-positive", "--port", "MOCK", "--commands", "perf,adc.read,timer.arm 1000,timer.status"],
            ["--assert-positive", "--port", "MOCK", "--commands", "adc.read,timer.arm 70000,timer.status,perf"],
            ["--watchdog-test"], ["--watchdog-elf", str(self.elf)], ["--allow-watchdog-reset"],
            ["--watchdog-test", "--watchdog-elf", str(self.elf), "--flash", "--port", "MOCK"],
            ["--watchdog-test", "--watchdog-elf", str(self.elf), "--allow-watchdog-reset", "--port", "MOCK"],
            ["--watchdog-test", "--watchdog-elf", str(self.elf), "--allow-watchdog-reset", "--flash"],
            ["--command-timeout-seconds", "nan"], ["--boot-seconds", "-1"], ["--response-seconds", "inf"],
            ["--watchdog-wait-seconds", "0"], ["--soak-seconds", "nan"], ["--soak-interval", "0"],
            ["--commands", "perf\rreset"], ["--commands", "echo é"],
            ["--capture", str(self.image)], ["--metadata", str(self.manifest)],
        ]
        for args in cases:
            with self.subTest(args=args), self.assertRaises(SystemExit) as caught:
                self.invoke(*args)
            self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.swd_calls, [])
        self.serial_factory.assert_not_called()

    def test_positive_assertions_and_provenance_are_recorded(self) -> None:
        code, record = self.invoke("--port", "MOCK", "--assert-positive")
        self.assertEqual(code, 0)
        self.assertEqual(record["status"], "passed")
        self.assertTrue(record["positive_evidence"])
        self.assertFalse(record["watchdog_evidence"])
        self.assertEqual(record["provenance"], "candidate")
        self.assertIn("unverified", record["target_image_binding"])
        self.assertEqual(record["image_sha256"], hil.sha256(self.image))
        self.assertEqual(record["elf_sha256"], hil.sha256(self.elf))
        self.assertEqual(record["manifest_sha256"], hil.sha256(self.manifest))
        self.assertEqual(record["uart_capture"]["sha256"], hil.sha256(self.capture))
        self.assertTrue(passed(record["assertions"]))

    def test_byte_counts_do_not_prove_positive(self) -> None:
        def prompt_only(serial_port, raw, command, seconds):
            raw.write(b"efw> ")
            raw.flush()
            return 5
        code, record = self.invoke("--port", "MOCK", "--assert-positive", send=prompt_only)
        self.assertEqual(code, 1)
        self.assertEqual(record["status"], "failed")
        self.assertFalse(record["positive_evidence"])
        self.assertFalse(record["hardware_evidence"])
        self.assertTrue(self.capture.is_file())

    def test_capture_without_assertion_is_not_positive_acceptance(self) -> None:
        code, record = self.invoke("--port", "MOCK")
        self.assertEqual(code, 0)
        self.assertFalse(record["positive_evidence"])
        self.assertEqual(record["assertions"], [])
        self.assertIn("uart_capture", record)

    def test_manifest_blocks_before_probe_and_uart(self) -> None:
        code, record = self.invoke("--flash", "--port", "MOCK")
        self.assertEqual(code, 2)
        self.assertEqual(record["status"], "blocked")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.swd_calls, [])
        self.serial_factory.assert_not_called()

    def test_missing_probe_is_blocked_not_positive(self) -> None:
        self.fake_run = lambda command, cwd, timeout: subprocess.CompletedProcess(command, 0, "No available debug probes")
        code, record = self.invoke("--port", "MOCK", "--assert-positive")
        self.assertEqual(code, 2)
        self.assertFalse(record["positive_evidence"])
        self.assertFalse(record["hardware_evidence"])
        self.serial_factory.assert_not_called()

    def test_external_timeout_is_failed_with_partial_output(self) -> None:
        self.timeout_command = "list"
        code, record = self.invoke("--command-timeout-seconds", "0.5")
        self.assertEqual(code, 1)
        detail = next(s["detail"] for s in record["steps"] if s["name"] == "command-timeout")
        self.assertEqual(detail["timeout"], 0.5)
        self.assertEqual(detail["output"], "partial command output")
        self.assertFalse(record["hardware_evidence"])

    def test_watchdog_success_requires_pair_and_clear_to_set_without_extra_reset(self) -> None:
        self.windows = [b"efw> ", b"efw> "]
        code, record = self.invoke(*self.watchdog_args())
        self.assertEqual(code, 0)
        self.assertTrue(record["watchdog_evidence"])
        self.assertTrue(record["watchdog_pairing"]["matched"])
        self.assertEqual(record["watchdog_pre"]["perf"][-1]["fields"]["watchdog.reset_flags"], 0)
        self.assertEqual(record["watchdog_post"]["perf"][-1]["fields"]["watchdog.reset_flags"], hil.IWDGRSTF)
        self.assertEqual([c[0] for c in self.swd_calls], ["reset", "write32"])
        self.assertIn("flashed in this run", record["target_image_binding"])
        self.assertTrue(record["allow_unmanifested"])
        self.assertTrue(record["allow_watchdog_reset"])

    def test_watchdog_pair_mismatch_blocks_all_hardware(self) -> None:
        self.pair_bytes = b"other firmware"
        code, record = self.invoke(*self.watchdog_args())
        self.assertEqual(code, 1)
        self.assertFalse(record["watchdog_pairing"]["matched"])
        self.assertFalse(record["watchdog_evidence"])
        self.assertFalse(any("list" in c or "flash" in c for c in self.calls))
        self.assertEqual(self.swd_calls, [])
        self.serial_factory.assert_not_called()

    def test_watchdog_elf_must_be_same_selected_elf(self) -> None:
        args = self.watchdog_args() + ["--elf", str(self.root / "other.elf")]
        with self.assertRaises(SystemExit) as caught:
            self.invoke(*args)
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.calls, [])

    def test_watchdog_missing_or_invalid_trigger_stops_before_probe(self) -> None:
        for address in (None, 0x08000100, 0x20000101, 0x20008000):
            with self.subTest(address=address):
                args = self.watchdog_args()
                self.symbol.return_value = address
                code, record = self.invoke(*args)
                self.assertEqual(code, 1)
                self.assertFalse(record["watchdog_evidence"])
                self.assertEqual(self.calls, [])
                self.assertEqual(self.swd_calls, [])

    def test_watchdog_test_elf_rejected_in_ordinary_mode(self) -> None:
        self.symbol.return_value = 0x20000100
        code, record = self.invoke("--flash", "--allow-unmanifested")
        self.assertEqual(code, 1)
        self.assertFalse(record["hardware_evidence"])
        self.assertEqual(self.calls, [])

    def test_watchdog_stale_baseline_prevents_trigger(self) -> None:
        self.pre_flags = hil.IWDGRSTF
        code, record = self.invoke(*self.watchdog_args())
        self.assertEqual(code, 1)
        self.assertFalse(record["watchdog_evidence"])
        self.assertFalse(self.triggered)
        self.assertEqual([c[0] for c in self.swd_calls], ["reset"])

    def test_watchdog_no_reset_flag_is_not_success(self) -> None:
        self.post_flags = 0
        code, record = self.invoke(*self.watchdog_args())
        self.assertEqual(code, 1)
        self.assertTrue(self.triggered)
        self.assertFalse(record["watchdog_evidence"])
        self.assertFalse(record["hardware_evidence"])

    def test_watchdog_missing_reboot_prompt_is_failed_without_post_command(self) -> None:
        self.windows = [b"efw> ", b""]
        code, record = self.invoke(*self.watchdog_args())
        self.assertEqual(code, 1)
        self.assertTrue(self.triggered)
        self.assertFalse(record["watchdog_evidence"])
        self.assertNotIn("watchdog_post", record)

    def test_flash_timeout_stops_before_uart(self) -> None:
        self.timeout_command = "flash"
        code, record = self.invoke("--flash", "--allow-unmanifested", "--port", "MOCK")
        self.assertEqual(code, 1)
        self.assertFalse(record["hardware_evidence"])
        self.serial_factory.assert_not_called()
        self.assertEqual(self.swd_calls, [])

    def test_watchdog_pairing_timeout_stops_before_probe(self) -> None:
        self.timeout_command = "arm-none-eabi-objcopy"
        code, record = self.invoke(*self.watchdog_args())
        self.assertEqual(code, 1)
        self.assertFalse(record["watchdog_evidence"])
        self.assertFalse(any("list" in command for command in self.calls))
        self.serial_factory.assert_not_called()

    def test_watchdog_reset_authorization_does_not_authorize_candidate_flash(self) -> None:
        args = self.watchdog_args()
        args.remove("--allow-unmanifested")
        code, record = self.invoke(*args)
        self.assertEqual(code, 2)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.swd_calls, [])
        self.assertFalse(record["watchdog_evidence"])

    def test_watchdog_missing_baseline_flag_prevents_trigger(self) -> None:
        def send(serial_port, raw, command, seconds):
            if command != "perf":
                return self.fake_send(serial_port, raw, command, seconds)
            data = perf().replace(b"watchdog.reset_flags=0\r\n", b"")
            raw.write(data)
            raw.flush()
            return len(data)
        code, record = self.invoke(*self.watchdog_args(), send=send)
        self.assertEqual(code, 1)
        self.assertFalse(self.triggered)
        self.assertFalse(record["watchdog_evidence"])

    def test_watchdog_trigger_timeout_keeps_pre_evidence(self) -> None:
        original = self.fake_swd
        def swd(cwd, target, *arguments, timeout, probe_id=None):
            if arguments[0] == "write32":
                raise subprocess.TimeoutExpired(["mock-pyocd", *arguments], timeout, output="trigger timeout")
            return original(cwd, target, *arguments, timeout=timeout, probe_id=probe_id)
        self.fake_swd = swd
        code, record = self.invoke(*self.watchdog_args())
        self.assertEqual(code, 1)
        self.assertIn("watchdog_pre", record)
        self.assertNotIn("watchdog_post", record)
        self.assertFalse(record["watchdog_evidence"])
        self.assertTrue(self.capture.is_file())

    def test_watchdog_truncated_post_perf_does_not_reuse_pre(self) -> None:
        def send(serial_port, raw, command, seconds):
            if not self.triggered or command != "perf":
                return self.fake_send(serial_port, raw, command, seconds)
            data = perf(**{"watchdog.reset_flags": hil.IWDGRSTF})[:-5]
            raw.write(data)
            raw.flush()
            return len(data)
        code, record = self.invoke(*self.watchdog_args(), send=send)
        self.assertEqual(code, 1)
        self.assertFalse(record["watchdog_evidence"])
        self.assertFalse(record["watchdog_post"]["perf"][-1]["complete"])

    def test_existing_capture_is_not_overwritten_or_used_as_evidence(self) -> None:
        self.capture.write_bytes(POSITIVE)
        code, record = self.invoke("--port", "MOCK", "--assert-positive")
        self.assertEqual(code, 1)
        self.assertEqual(self.capture.read_bytes(), POSITIVE)
        self.assertFalse(record["positive_evidence"])
        self.serial_factory.assert_not_called()

    def test_uart_exception_keeps_capture_and_metadata(self) -> None:
        def broken_send(*args):
            raise OSError("mock UART disconnected")
        code, record = self.invoke("--port", "MOCK", "--assert-positive", send=broken_send)
        self.assertEqual(code, 1)
        self.assertEqual(self.capture.read_bytes(), b"efw> ")
        self.assertFalse(record["positive_evidence"])


class TransportTests(unittest.TestCase):
    def test_subprocess_timeout_is_always_supplied(self) -> None:
        with patch.object(hil.subprocess, "run") as execute:
            hil.run(["mock"], Path.cwd(), 1.25)
        self.assertEqual(execute.call_args.kwargs["timeout"], 1.25)
        self.assertFalse(execute.call_args.kwargs["check"])

    def test_uart_short_write_fails(self) -> None:
        port = Mock()
        port.write.return_value = 1
        with patch.object(hil, "read_window") as read, self.assertRaises(RuntimeError):
            hil.send_uart_command(port, io.BytesIO(), "perf", 0.1)
        read.assert_not_called()

    def test_read_window_retains_all_chunks(self) -> None:
        port = Mock()
        port.read.side_effect = [b"adc.res", b"ult\r\n"]
        output = io.BytesIO()
        with patch.object(hil.time, "monotonic", side_effect=[0, 0.1, 0.2, 1.1]):
            raw = hil.read_window(port, output, 1.0)
        self.assertEqual(raw, b"adc.result\r\n")
        self.assertEqual(output.getvalue(), raw)


if __name__ == "__main__":
    unittest.main()
