#!/usr/bin/env python3
"""Capture STM32G431 HIL evidence without treating missing evidence as success.

UART capture alone is not peripheral acceptance: use --assert-positive for the
ADC/TIM6 checks. Watchdog injection is a separate destructive mode requiring
--watchdog-test, --watchdog-elf, --allow-watchdog-reset, --flash and --port.
An unmanifested candidate additionally requires --allow-unmanifested. No option
updates the protected manifest. Missing hardware exits 2; failed evidence exits 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO


TARGET_REL = Path("examples/stm32_g431_cmd_demo")
DEFAULT_MANIFEST = TARGET_REL / "release.sha256"
DEFAULT_TARGET = "stm32g431rbtx"
DEFAULT_COMMANDS = ("help", "status", "hal.list", "adc.read", "timer.arm 1000", "timer.status", "perf")
SYMBOL_RE = re.compile(r"^\s*([0-9a-fA-F]+)\s+[A-Za-z?]\s+(\S+)\s*$")
IWDGRSTF = 1 << 29
COMMAND_TIMEOUT = 30.0


def run(command: list[str], cwd: Path, timeout: float = COMMAND_TIMEOUT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, check=False, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_manifest(path: Path) -> dict[str, str]:
    records: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split(maxsplit=1)
        if len(fields) == 2 and re.fullmatch(r"[0-9a-fA-F]{64}", fields[0]):
            records[fields[1].lstrip("*")] = fields[0].lower()
    return records


def symbol_address(elf: Path, symbol: str, timeout: float = COMMAND_TIMEOUT) -> int | None:
    result = run(["arm-none-eabi-nm", "-C", "--defined-only", str(elf)], elf.parent, timeout)
    if result.returncode != 0:
        raise RuntimeError(f"nm failed for {elf}:\n{result.stdout}")
    for line in result.stdout.splitlines():
        match = SYMBOL_RE.match(line)
        if match and match.group(2) == symbol:
            return int(match.group(1), 16)
    return None


def pyocd_executable() -> str | None:
    """Prefer native Windows pyOCD so WSL can access the USB HID probe."""
    return shutil.which("pyocd.exe") or shutil.which("pyocd")


def pyocd(cwd: Path, target: str, *arguments: str, timeout: float = COMMAND_TIMEOUT,
          probe_id: str | None = None) -> tuple[int, str]:
    executable = pyocd_executable()
    if executable is None:
        return 127, "pyocd is not installed"
    command = [executable, "commander", "--no-config", "-t", target]
    if probe_id:
        command.extend(("-u", probe_id))
    if arguments:
        # pyOCD 0.46.x accepts commander commands through one -c value.
        command.extend(("-c", " ".join(arguments)))
    result = run(command, cwd, timeout)
    return result.returncode, result.stdout


def probe_unique_ids(output: str) -> list[str]:
    """Extract unique IDs from current pyOCD tables and legacy JSON output."""
    try:
        discovery = json.loads(output)
    except (TypeError, ValueError):
        discovery = None
    if isinstance(discovery, dict):
        probes = discovery.get("probes")
        if isinstance(probes, list):
            return [
                item["unique_id"].strip()
                for item in probes
                if isinstance(item, dict)
                and isinstance(item.get("unique_id"), str)
                and item["unique_id"].strip()
            ]
    ansi = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
    records: list[str] = []
    for raw in output.splitlines():
        line = ansi.sub("", raw)
        if "|" in line:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        else:
            cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip())]
        if len(cells) >= 3 and re.fullmatch(r"\d+", cells[0]):
            unique_id = cells[2]
            if unique_id and unique_id.lower() != "unique id":
                records.append(unique_id)
    return records


def read_window(serial_port: object, output: BinaryIO, seconds: float) -> bytes:
    data = bytearray()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        chunk = serial_port.read(256)  # type: ignore[attr-defined]
        if chunk:
            output.write(chunk)
            output.flush()
            data.extend(chunk)
        else:
            time.sleep(0.005)
    return bytes(data)


def send_uart_command(serial_port: object, output: BinaryIO, command: str, response_seconds: float) -> int:
    wire = (command + "\r\n").encode("ascii")
    if serial_port.write(wire) != len(wire):  # type: ignore[attr-defined]
        raise RuntimeError(f"short UART write for {command!r}")
    serial_port.flush()  # type: ignore[attr-defined]
    return len(read_window(serial_port, output, response_seconds))


def parse_capture(raw: bytes) -> dict[str, object]:
    """Parse the entire raw stream, not individual command read windows.

    Prompts can immediately precede asynchronous result lines. Only newline-
    terminated lines are evidence; a perf frame must end in a prompt and include
    the firmware's last ordinary perf field. Never merge fields across frames.
    """
    issues: list[str] = []
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        text = raw.decode("ascii", errors="replace")
        issues.append("capture is not ASCII")
    if any(ord(char) < 32 and char not in "\r\n\t" or ord(char) == 127 for char in text):
        issues.append("capture contains control bytes")
    frames: list[dict[str, object]] = []
    events: list[dict[str, object]] = []
    frame: dict[str, object] | None = None
    patterns = (
        ("adc_pending", r"adc\.read PENDING"),
        ("adc_result", r"adc\.result state=(\w+) sample=(\d+) actual=(\d+)"),
        ("timer_pending", r"timer\.arm PENDING us=(\d+)"),
        ("timer_result", r"timer\.result state=(\w+) period_us=(\d+) actual=(\d+)"),
        ("timer_status", r"timer6 state=(\w+) period_us=(\d+) result=(-?\d+)"),
    )
    # Include prompt tokens explicitly so a partial last perf cannot reuse an
    # earlier complete frame. Offsets refer to the original ASCII/raw bytes.
    offset = 0
    for token in re.split(r"(efw> |[^\r\n]*\r?\n)", text):
        start = offset
        offset += len(token)
        if not token:
            continue
        if token == "efw> ":
            if frame is not None:
                fields = frame["fields"]
                frame["complete"] = "scheduler.deadline_miss" in fields and not frame["errors"]
                frame["end_offset"] = offset
                frame = None
            continue
        # A regex line token may itself start with a prompt.
        if token.startswith("efw> "):
            if frame is not None:
                frame["complete"] = "scheduler.deadline_miss" in frame["fields"] and not frame["errors"]
                frame["end_offset"] = start + 5
                frame = None
            token = token[5:]
            start += 5
        if not token.endswith("\n"):
            if token.strip():
                issues.append(f"unterminated line at byte {start}")
            continue
        line = token.rstrip("\r\n")
        header = re.fullmatch(r"dwt=(\d{1,10}) core_hz=(\d{1,10})", line)
        if header:
            if frame is not None:
                issues.append("perf frame interrupted before prompt")
            frame = {"offset": start, "complete": False, "fields": {
                "dwt": int(header[1]), "core_hz": int(header[2])}, "errors": []}
            frames.append(frame)
            continue
        if line.startswith("dwt="):
            issues.append(f"malformed perf header: {line}")
        if line.startswith("error:"):
            issues.append(line)
        for kind, pattern in patterns:
            match = re.fullmatch(pattern, line)
            if match:
                events.append({"kind": kind, "offset": start, "values": list(match.groups())})
                break
        else:
            if line.startswith(("adc.read PENDING", "adc.result", "timer.arm PENDING", "timer.result", "timer6 state=")):
                issues.append(f"malformed evidence line: {line}")
        if frame is not None and line:
            field = re.fullmatch(r"([a-z][a-z0-9_.]*)=(-?\d{1,10})", line)
            if field:
                fields = frame["fields"]
                if field[1] in fields:
                    frame["errors"].append(f"duplicate field: {field[1]}")
                value = int(field[2])
                if not -0x80000000 <= value <= 0xFFFFFFFF:
                    frame["errors"].append(f"out-of-range field: {field[1]}")
                fields[field[1]] = value
            else:
                frame["errors"].append(f"malformed perf line: {line}")
        elif re.fullmatch(r"[a-z][a-z0-9_.]*=.*", line):
            issues.append(f"perf field outside a frame: {line}")
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "issues": issues, "events": events, "perf": frames}


def assertion(name: str, passed: bool, actual: object, expected: object) -> dict[str, object]:
    return {"name": name, "passed": bool(passed), "actual": actual, "expected": expected}


def perf_assertions(parsed: dict[str, object], prefix: str) -> list[dict[str, object]]:
    frames = parsed["perf"]
    return [assertion(prefix + ".capture", not parsed["issues"], parsed["issues"], []),
            assertion(prefix + ".perf_complete", bool(frames) and all(f["complete"] for f in frames),
                      frames, "one or more complete, unambiguous perf frames")]


def positive_assertions(parsed: dict[str, object]) -> list[dict[str, object]]:
    checks = perf_assertions(parsed, "positive")
    events = parsed["events"]
    by_kind = {kind: [e for e in events if e["kind"] == kind] for kind in
               ("adc_pending", "adc_result", "timer_pending", "timer_result", "timer_status")}
    for kind, matches in by_kind.items():
        checks.append(assertion("positive." + kind + ".count", len(matches) == 1, len(matches), 1))
    if all(len(matches) == 1 for matches in by_kind.values()):
        adc_pending, adc, timer_pending, timer, status = (by_kind[kind][0] for kind in by_kind)
        checks.append(assertion("positive.adc", adc_pending["offset"] < adc["offset"] and
                                adc["values"][0] == "COMPLETE" and 0 <= int(adc["values"][1]) <= 4095 and
                                int(adc["values"][2]) == 4, adc, "PENDING then COMPLETE, 12-bit sample, actual=4"))
        period = int(timer_pending["values"][0])
        checks.append(assertion("positive.timer", timer_pending["offset"] < timer["offset"] and
                                timer["values"] == ["COMPLETE", str(period), "0"] and
                                status["values"] == ["COMPLETE", str(period), "0"] and
                                status["offset"] > timer_pending["offset"] and 1 <= period <= 65536,
                                [timer_pending, timer, status], "safe period; COMPLETE result and status, result=0"))
        frames = parsed["perf"]
        checks.append(assertion("positive.perf_after_results", bool(frames) and frames[-1]["offset"] >
                                max(adc["offset"], timer["offset"], status["offset"]),
                                frames[-1]["offset"] if frames else None, "perf after ADC/TIM6 results and timer.status"))
    frames = parsed["perf"]
    fields = frames[-1]["fields"] if frames else {}
    for key in ("adc.complete", "timer.complete", "scheduler.run_count", "watchdog.feed_count"):
        value = fields.get(key)
        checks.append(assertion("positive." + key, isinstance(value, int) and value > 0, value, "> 0"))
    for key in ("adc.error", "timer.error", "rx.overflow", "rx.error", "tx.overflow", "tx.error",
                "fault.last_flags", "fault.last_status", "safe.count", "safe.last_status", "scheduler.deadline_miss"):
        checks.append(assertion("positive." + key, fields.get(key) == 0, fields.get(key), 0))
    checks.append(assertion("positive.watchdog.active", fields.get("watchdog.active") == 1,
                            fields.get("watchdog.active"), 1))
    flags = [frame["fields"].get("watchdog.reset_flags") for frame in frames]
    checks.append(assertion("positive.no_iwdg_reset", bool(flags) and all(
        isinstance(value, int) and 0 <= value <= 0xFFFFFFFF and not value & IWDGRSTF for value in flags),
        flags, "IWDGRSTF clear in every perf frame"))
    return checks


def watchdog_assertions(parsed: dict[str, object], phase: str) -> list[dict[str, object]]:
    checks = perf_assertions(parsed, "watchdog." + phase)
    frames = parsed["perf"]
    fields = frames[-1]["fields"] if frames else {}
    flags = fields.get("watchdog.reset_flags")
    checks.append(assertion("watchdog." + phase + ".iwdgrstf", isinstance(flags, int) and
                            0 <= flags <= 0xFFFFFFFF and bool(flags & IWDGRSTF) == (phase == "post"),
                            flags, "set" if phase == "post" else "clear"))
    for key in ("watchdog.active", "watchdog.feed_count"):
        value = fields.get(key)
        checks.append(assertion("watchdog." + phase + "." + key,
                                value == 1 if key.endswith("active") else isinstance(value, int) and value > 0,
                                value, 1 if key.endswith("active") else "> 0"))
    return checks


def resolve(path: Path, root: Path) -> Path:
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--image", type=Path, default=TARGET_REL / "build" / "efw_g431_cmd_demo.bin")
    parser.add_argument("--elf", type=Path, help="ELF paired with --image")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--target", default=DEFAULT_TARGET)
    parser.add_argument("--flash", action="store_true")
    parser.add_argument("--readback", action="store_true")
    parser.add_argument("--port", help="UART port for raw ASCII console capture")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--commands", default=",".join(DEFAULT_COMMANDS), help="comma-separated ASCII commands; perf must be last for --assert-positive")
    parser.add_argument("--response-seconds", type=float, default=0.35)
    parser.add_argument("--boot-seconds", type=float, default=1.0)
    parser.add_argument("--command-timeout-seconds", type=float, default=COMMAND_TIMEOUT, help="timeout for each external command")
    parser.add_argument("--no-prompt-check", action="store_true")
    parser.add_argument("--capture", type=Path, help="binary UART capture path")
    parser.add_argument("--assert-positive", action="store_true", help="fail unless the full capture proves positive ADC/TIM6 operation")
    parser.add_argument("--soak-seconds", type=float, default=0.0)
    parser.add_argument("--soak-interval", type=float, default=1.0)
    parser.add_argument("--watchdog-test", action="store_true", help="inject a watchdog hang, then verify IWDGRSTF")
    parser.add_argument("--watchdog-elf", type=Path, help="same ELF as --elf, containing g_watchdog_test_trigger")
    parser.add_argument("--allow-watchdog-reset", action="store_true", help="explicitly authorize intentional watchdog reset (not a flash authorization)")
    parser.add_argument("--watchdog-wait-seconds", type=float, default=2.0, help="bounded reset/boot capture window after injection")
    parser.add_argument("--allow-unmanifested", action="store_true", help="explicitly allow a reviewed candidate image to be flashed")
    parser.add_argument("--metadata", type=Path, help="JSON run record path")
    args = parser.parse_args()
    for name in ("response_seconds", "boot_seconds", "command_timeout_seconds", "soak_interval", "watchdog_wait_seconds", "soak_seconds"):
        value = getattr(args, name)
        if not math.isfinite(value) or value < 0 or (value == 0 and name != "soak_seconds"):
            parser.error(f"--{name.replace('_', '-')} must be finite and {'nonnegative' if name == 'soak_seconds' else 'positive'}")
    commands = [command.strip() for command in args.commands.split(",") if command.strip()]
    if any(not command.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in command) for command in commands):
        parser.error("commands must be single-line printable ASCII")
    if args.assert_positive:
        if not args.port or args.no_prompt_check or args.watchdog_test:
            parser.error("--assert-positive requires --port and prompt checks, and is separate from --watchdog-test")
        timer_commands = [c for c in commands if c.startswith("timer.arm ")]
        if (not commands or commands[-1] != "perf" or commands.count("adc.read") != 1 or
                commands.count("timer.status") != 1 or len(timer_commands) != 1 or
                not re.fullmatch(r"timer.arm (?:[1-9]\d*)", timer_commands[0]) or
                not 1 <= int(timer_commands[0].split()[1]) <= 65536):
            parser.error("--assert-positive requires one adc.read, one safe timer.arm, one timer.status, and perf last")
    if args.watchdog_test:
        if not (args.watchdog_elf and args.allow_watchdog_reset and args.flash and args.port) or args.no_prompt_check:
            parser.error("--watchdog-test requires --watchdog-elf, --allow-watchdog-reset, --flash, --port and prompt checks")
    elif args.watchdog_elf or args.allow_watchdog_reset:
        parser.error("--watchdog-elf and --allow-watchdog-reset are only valid with --watchdog-test")

    root = args.root.resolve()
    target_dir = root / TARGET_REL
    image = resolve(args.image, root)
    elf = resolve(args.elf, root) if args.elf else image.with_suffix(".elf")
    watchdog_elf = resolve(args.watchdog_elf, root) if args.watchdog_elf else None
    if watchdog_elf and watchdog_elf != elf:
        parser.error("--watchdog-elf must be the same file as --elf (or the image's default sibling ELF)")
    manifest = resolve(args.manifest, root)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    capture = resolve(args.capture, root) if args.capture else target_dir / ".hil" / f"g431-{stamp}.uart.bin"
    metadata = resolve(args.metadata, root) if args.metadata else target_dir / ".hil" / f"g431-{stamp}.json"
    if capture == metadata or capture in (image, elf, manifest) or metadata in (image, elf, manifest):
        parser.error("evidence paths must be distinct from each other and from input artifacts")
    metadata.parent.mkdir(parents=True, exist_ok=True)
    capture.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, object] = {
        "started_at_utc": stamp, "host": platform.platform(), "target": args.target,
        "image": str(image), "elf": str(elf), "manifest": str(manifest), "commands": commands,
        "capture": str(capture), "flash_requested": args.flash, "readback_requested": args.readback,
        "positive_assertions_requested": args.assert_positive, "watchdog_test_requested": args.watchdog_test,
        "allow_unmanifested": args.allow_unmanifested, "allow_watchdog_reset": args.allow_watchdog_reset,
        "watchdog_elf": str(watchdog_elf) if watchdog_elf else None,
        "command_timeout_seconds": args.command_timeout_seconds,
        "watchdog_wait_seconds": args.watchdog_wait_seconds, "soak_seconds_requested": args.soak_seconds,
        "provenance": "unknown", "target_image_binding": "unverified: local artifact hashes alone do not identify running firmware",
        "positive_evidence": False, "watchdog_evidence": False, "steps": [], "assertions": [],
    }
    blocked = False
    failed = False
    captured = False
    flashed = False
    timeout = args.command_timeout_seconds

    def step(name: str, status: str, detail: object = "") -> None:
        record["steps"].append({"name": name, "status": status, "detail": detail})

    def check(checks: list[dict[str, object]]) -> bool:
        nonlocal failed
        record["assertions"].extend(checks)
        passed = all(item["passed"] for item in checks)
        failed |= not passed
        return passed

    def swd(*arguments: str) -> tuple[int, str]:
        # Read-only HIL may use the sole probe selected during preflight. Any
        # destructive run must retain the UID binding on every commander call.
        selected_probe = probe_id if args.flash else None
        return pyocd(root, args.target, *arguments, timeout=timeout, probe_id=selected_probe)

    probe_id: str | None = None
    try:
        if not image.is_file():
            raise RuntimeError(f"missing image: {image}")
        actual_hash = sha256(image)
        record["image_sha256"] = actual_hash
        protected_hashes = parse_manifest(manifest) if manifest.is_file() else {}
        record["manifest_sha256"] = sha256(manifest) if manifest.is_file() else None
        manifest_match = actual_hash in protected_hashes.values()
        record["protected_manifest_match"] = manifest_match
        record["provenance"] = "verified" if manifest_match else "candidate"
        if args.flash and not manifest_match and not args.allow_unmanifested:
            step("manifest-gate", "blocked", "image hash is not in protected manifest; --allow-unmanifested requires candidate review")
            blocked = True
        step("image", "ok", {"sha256": actual_hash, "manifest_match": manifest_match})
        trigger_address = None
        if not blocked and elf.is_file():
            record["elf_sha256"] = sha256(elf)
            if args.watchdog_test or args.readback or args.flash:
                trigger_address = symbol_address(elf, "g_watchdog_test_trigger", timeout)
                if trigger_address is not None and not args.watchdog_test:
                    raise RuntimeError("watchdog-test ELF requires explicit --watchdog-test mode and reset authorization")
        if not blocked and args.watchdog_test:
            if trigger_address is None or not 0x20000000 <= trigger_address <= 0x20007FFC or trigger_address % 4:
                raise RuntimeError("watchdog ELF missing a word-aligned SRAM g_watchdog_test_trigger")
            # File names do not prove pairing. Compare the exact loadable BIN
            # reconstructed from this ELF before any probe/flash/reset/write.
            with tempfile.TemporaryDirectory(prefix="g431-hil-pair-") as directory:
                paired_bin = Path(directory) / "paired.bin"
                result = run(["arm-none-eabi-objcopy", "-O", "binary", str(elf), str(paired_bin)], root, timeout)
                if result.returncode != 0 or not paired_bin.is_file():
                    raise RuntimeError(f"ELF/BIN pairing failed: {result.stdout}")
                paired_hash = sha256(paired_bin)
            record["watchdog_pairing"] = {"elf": str(elf), "elf_sha256": record["elf_sha256"],
                                           "image_sha256": actual_hash, "elf_binary_sha256": paired_hash,
                                           "matched": paired_hash == actual_hash}
            if paired_hash != actual_hash:
                raise RuntimeError("watchdog ELF loadable bytes do not match --image")
            step("watchdog-pairing", "ok", record["watchdog_pairing"])
        pyocd_path = pyocd_executable() if not blocked else None
        if not blocked:
            if pyocd_path is None:
                step("probe", "blocked", "pyocd is not installed")
                blocked = True
            else:
                probe = run([pyocd_path, "list", "-p", "--no-config"], root, timeout)
                record["probe_list"] = probe.stdout
                probe_ids = probe_unique_ids(probe.stdout)
                if probe.returncode != 0 or len(probe_ids) != 1:
                    detail = probe.stdout.strip() or "no unique probe identity"
                    step("probe", "blocked", {"output": detail, "probe_ids": probe_ids})
                    blocked = True
                else:
                    probe_id = probe_ids[0]
                    record["probe_id"] = probe_id
                    step("probe", "ok", {"output": probe.stdout.strip(), "probe_id": probe_id})
        if not blocked and args.flash:
            # Refuse artifact changes between preflight authorization and flash.
            if sha256(image) != actual_hash or (args.watchdog_test and sha256(elf) != record["elf_sha256"]):
                raise RuntimeError("artifact changed after preflight")
            flash = run([pyocd_path, "flash", "--no-config", "-t", args.target,
                         "-u", probe_id, str(image)], root, timeout)
            step("flash", "ok" if flash.returncode == 0 else "failed", flash.stdout)
            if flash.returncode != 0:
                raise RuntimeError("flash failed")
            flashed = True
            record["target_image_binding"] = "flashed in this run (not independent flash readback verification)"
        if not blocked and args.readback:
            readback: list[dict[str, object]] = []

            def read_words(address: int, count: int, name: str) -> None:
                code, output = swd("read32", hex(address), str(count))
                readback.append({"name": name, "address": hex(address), "count": count, "returncode": code, "output": output})
                record["swd_readback"] = readback
                if code != 0:
                    raise RuntimeError(f"SWD read failed: {name}")

            read_words(0x08000000, 4, "vector")
            safe_address = symbol_address(elf, "g_efw_g431_safe_state", timeout) if elf.is_file() else None
            if safe_address is None:
                raise RuntimeError("g_efw_g431_safe_state not found in ELF")
            read_words(safe_address, 28, "g_efw_g431_safe_state")
            step("readback", "ok", readback)
        if not blocked and args.port:
            try:
                import serial  # type: ignore
            except ImportError:
                step("uart", "blocked", "pyserial is not installed")
                blocked = True
            else:
                uart_detail: dict[str, object] = {"port": args.port, "baud": args.baud, "commands": commands, "responses": []}
                record["uart"] = uart_detail
                with capture.open("xb") as raw, serial.Serial(args.port, args.baud, timeout=0.05, write_timeout=timeout) as serial_port:
                    captured = True
                    serial_port.reset_input_buffer()
                    code, output = swd("reset")
                    step("uart-reset", "ok" if code == 0 else "failed", output)
                    if code != 0:
                        raise RuntimeError("SWD reset failed")
                    boot = read_window(serial_port, raw, args.boot_seconds)
                    uart_detail["boot_bytes"] = len(boot)
                    if not args.no_prompt_check and b"efw> " not in boot:
                        raise RuntimeError("ASCII prompt 'efw> ' not observed; raw capture retained")
                    for command in commands:
                        uart_detail["responses"].append({"command": command, "bytes": send_uart_command(serial_port, raw, command, args.response_seconds)})
                    soak_end = time.monotonic() + args.soak_seconds
                    next_soak = time.monotonic()
                    while time.monotonic() < soak_end:
                        if time.monotonic() >= next_soak:
                            uart_detail["responses"].append({"command": "soak:perf", "bytes": send_uart_command(serial_port, raw, "perf", args.response_seconds)})
                            next_soak += max(0.05, args.soak_interval)
                        else:
                            read_window(serial_port, raw, min(0.05, max(0, soak_end - time.monotonic())))
                    if args.watchdog_test:
                        # Obtain a fresh baseline even with a custom command list.
                        send_uart_command(serial_port, raw, "perf", args.response_seconds)
                        pre = parse_capture(capture.read_bytes())
                        record["watchdog_pre"] = pre
                        if not check(watchdog_assertions(pre, "pre")):
                            raise RuntimeError("watchdog baseline not proven; trigger was not written")
                        post_offset = raw.tell()
                        code, output = swd("write32", hex(trigger_address), "0x57444754")
                        step("watchdog-trigger", "ok" if code == 0 else "failed", {"address": hex(trigger_address), "output": output, "post_offset": post_offset})
                        if code != 0:
                            raise RuntimeError("watchdog trigger write failed")
                        # No host reset here: only the injected IWDG may reboot.
                        reboot = read_window(serial_port, raw, args.watchdog_wait_seconds)
                        if not check([assertion("watchdog.reboot_prompt", b"efw> " in reboot, len(reboot), "fresh prompt after injection")]):
                            raise RuntimeError("watchdog reboot prompt missing within wait window")
                        send_uart_command(serial_port, raw, "perf", args.response_seconds)
                        post = parse_capture(capture.read_bytes()[post_offset:])
                        record["watchdog_post"] = post
                        record["watchdog_evidence"] = check(watchdog_assertions(post, "post"))
                step("uart", "ok" if not failed else "failed", uart_detail)
    except subprocess.TimeoutExpired as exc:
        output = exc.output.decode(errors="replace") if isinstance(exc.output, bytes) else exc.output
        step("command-timeout", "failed", {"command": exc.cmd, "timeout": exc.timeout, "output": output})
        failed = True
    except (OSError, RuntimeError, ValueError) as exc:
        step("execution", "failed", str(exc))
        failed = True
    finally:
        if captured:
            try:
                parsed = parse_capture(capture.read_bytes())
                record["uart_capture"] = parsed
                if args.assert_positive:
                    record["positive_evidence"] = check(positive_assertions(parsed))
            except (OSError, ValueError) as exc:
                step("capture-validation", "failed", str(exc))
                failed = True
                check([assertion("capture.readable", False, str(exc), "readable, parseable raw capture")])
        elif args.assert_positive:
            check([assertion("positive.capture_available", False, None, "UART capture from this run")])
        if args.watchdog_test and not record["watchdog_evidence"]:
            check([assertion("watchdog.reset_proven", False, None, "authorized trigger and pre/post IWDGRSTF evidence")])
        record["finished_at_utc"] = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        record["status"] = "blocked" if blocked else ("failed" if failed else "passed")
        record["hardware_evidence"] = not blocked and not failed and bool(captured or args.readback or flashed)
        metadata.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"G431 HIL: {record['status']}; metadata={metadata}")
    if captured:
        print(f"G431 HIL: raw UART capture={capture}")
    return 2 if blocked else (1 if failed else 0)


if __name__ == "__main__":
    raise SystemExit(main())
