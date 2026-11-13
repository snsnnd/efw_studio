#!/usr/bin/env python3
"""Run explicit STM32G431 HIL steps without fabricating missing evidence.

The script checks the probe before flashing, keeps UART bytes in a binary raw
capture, records SWD command output, and writes a JSON run record.  It exits
with status 2 when the requested hardware is unavailable.  An image whose
hash is not in the protected manifest requires the explicit
``--allow-unmanifested`` acknowledgement and is still only a candidate HIL
image; this flag never changes the manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO


TARGET_REL = Path("examples/stm32_g431_cmd_demo")
DEFAULT_MANIFEST = TARGET_REL / "release.sha256"
DEFAULT_TARGET = "stm32g431rbtx"
DEFAULT_COMMANDS = ("help", "status", "hal.list", "perf", "adc.read", "timer.arm 1000", "timer.status")
SYMBOL_RE = re.compile(r"^\s*([0-9a-fA-F]+)\s+[A-Za-z?]\s+(\S+)\s*$")


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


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


def symbol_address(elf: Path, symbol: str) -> int | None:
    result = run(["arm-none-eabi-nm", "-C", "--defined-only", str(elf)], elf.parent)
    if result.returncode != 0:
        raise RuntimeError(f"nm failed for {elf}:\n{result.stdout}")
    for line in result.stdout.splitlines():
        match = SYMBOL_RE.match(line)
        if match and match.group(2) == symbol:
            return int(match.group(1), 16)
    return None


def pyocd(cwd: Path, target: str, *arguments: str) -> tuple[int, str]:
    result = run(["pyocd", "commander", "-t", target, *arguments], cwd)
    return result.returncode, result.stdout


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


def send_uart_command(
    serial_port: object,
    output: BinaryIO,
    command: str,
    response_seconds: float,
) -> int:
    wire = (command + "\r\n").encode("ascii")
    serial_port.write(wire)  # type: ignore[attr-defined]
    serial_port.flush()  # type: ignore[attr-defined]
    data = read_window(serial_port, output, response_seconds)
    return len(data)


def resolve(path: Path, root: Path) -> Path:
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--image", type=Path, default=TARGET_REL / "build" / "efw_g431_cmd_demo.bin")
    parser.add_argument("--elf", type=Path, help="ELF used for safe-state symbol readback")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--target", default=DEFAULT_TARGET)
    parser.add_argument("--flash", action="store_true", help="flash --image after probe and image checks")
    parser.add_argument("--readback", action="store_true", help="read vector and exported safe-state registers over SWD")
    parser.add_argument("--port", help="UART port for raw ASCII console capture")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--commands", default=",".join(DEFAULT_COMMANDS), help="comma-separated ASCII commands")
    parser.add_argument("--response-seconds", type=float, default=0.35)
    parser.add_argument("--boot-seconds", type=float, default=1.0)
    parser.add_argument("--no-prompt-check", action="store_true")
    parser.add_argument("--capture", type=Path, help="binary UART capture path")
    parser.add_argument("--soak-seconds", type=float, default=0.0)
    parser.add_argument("--soak-interval", type=float, default=1.0)
    parser.add_argument("--watchdog-test", action="store_true", help="write the watchdog test trigger over SWD")
    parser.add_argument("--watchdog-elf", type=Path, help="watchdog-test ELF containing g_watchdog_test_trigger")
    parser.add_argument("--watchdog-wait-seconds", type=float, default=2.0)
    parser.add_argument("--allow-unmanifested", action="store_true", help="explicitly allow a candidate image to be flashed")
    parser.add_argument("--metadata", type=Path, help="JSON run record path")
    args = parser.parse_args()

    root = args.root.resolve()
    target_dir = root / TARGET_REL
    image = resolve(args.image, root)
    elf = resolve(args.elf, root) if args.elf else image.with_suffix(".elf")
    manifest = resolve(args.manifest, root)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    capture = resolve(args.capture, root) if args.capture else target_dir / ".hil" / f"g431-{stamp}.uart.bin"
    metadata = resolve(args.metadata, root) if args.metadata else target_dir / ".hil" / f"g431-{stamp}.json"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    capture.parent.mkdir(parents=True, exist_ok=True)

    record: dict[str, object] = {
        "started_at_utc": stamp,
        "host": platform.platform(),
        "target": args.target,
        "image": str(image),
        "elf": str(elf),
        "manifest": str(manifest),
        "commands": [command for command in args.commands.split(",") if command],
        "capture": str(capture),
        "flash_requested": args.flash,
        "readback_requested": args.readback,
        "watchdog_test_requested": args.watchdog_test,
        "soak_seconds_requested": args.soak_seconds,
        "steps": [],
    }
    blocked = False
    failed = False

    def step(name: str, status: str, detail: object = "") -> None:
        record["steps"].append({"name": name, "status": status, "detail": detail})  # type: ignore[union-attr]

    if not image.is_file():
        step("image", "failed", f"missing image: {image}")
        failed = True
    else:
        actual_hash = sha256(image)
        record["image_sha256"] = actual_hash
        try:
            protected_hashes = parse_manifest(manifest) if manifest.is_file() else {}
        except OSError as exc:
            step("manifest", "failed", str(exc))
            failed = True
            protected_hashes = {}
        manifest_match = actual_hash in protected_hashes.values()
        record["protected_manifest_match"] = manifest_match
        if args.flash and not manifest_match and not args.allow_unmanifested:
            step("manifest-gate", "blocked", "image hash is not in protected manifest; use --allow-unmanifested only for a reviewed candidate")
            blocked = True
        else:
            step("image", "ok", {"sha256": actual_hash, "manifest_match": manifest_match})

    pyocd_path = shutil.which("pyocd")
    if pyocd_path is None:
        step("probe", "blocked", "pyocd is not installed")
        blocked = True
    else:
        probe = run([pyocd_path, "list"], root)
        record["probe_list"] = probe.stdout
        if probe.returncode != 0 or "No available debug probes" in probe.stdout:
            step("probe", "blocked", probe.stdout.strip())
            blocked = True
        else:
            step("probe", "ok", probe.stdout.strip())

    if not blocked and not failed and args.flash:
        flash = run([pyocd_path, "flash", "-t", args.target, str(image)], root)  # type: ignore[arg-type]
        step("flash", "ok" if flash.returncode == 0 else "failed", flash.stdout.strip())
        failed |= flash.returncode != 0

    if not blocked and not failed and args.readback:
        readback: list[dict[str, object]] = []

        def read_words(address: int, count: int, name: str) -> None:
            nonlocal failed
            code, output = pyocd(root, args.target, "read32", hex(address), str(count))
            readback.append({"name": name, "address": hex(address), "count": count, "returncode": code, "output": output})
            failed |= code != 0

        read_words(0x08000000, 4, "vector")
        if elf.is_file():
            try:
                safe_address = symbol_address(elf, "g_efw_g431_safe_state")
            except RuntimeError as exc:
                step("safe-state-symbol", "failed", str(exc))
                safe_address = None
                failed = True
            if safe_address is not None:
                read_words(safe_address, 7, "g_efw_g431_safe_state")
            elif not failed:
                step("safe-state-symbol", "failed", "g_efw_g431_safe_state not found in ELF")
                failed = True
        else:
            step("safe-state-symbol", "failed", f"missing ELF: {elf}")
            failed = True
        record["swd_readback"] = readback
        step("readback", "ok" if not failed else "failed", readback)

    if not blocked and not failed and args.port:
        try:
            import serial  # type: ignore
        except ImportError:
            step("uart", "blocked", "pyserial is not installed")
            blocked = True
        else:
            uart_detail: dict[str, object] = {"port": args.port, "baud": args.baud, "commands": record["commands"]}
            try:
                with serial.Serial(args.port, args.baud, timeout=0.05) as serial_port, capture.open("wb") as raw:
                    serial_port.reset_input_buffer()
                    code, output = pyocd(root, args.target, "reset")
                    if code != 0:
                        raise RuntimeError(f"SWD reset failed: {output.strip()}")
                    boot = read_window(serial_port, raw, args.boot_seconds)
                    uart_detail["boot_bytes"] = len(boot)
                    if not args.no_prompt_check and b"efw> " not in boot:
                        raise RuntimeError("ASCII prompt 'efw> ' not observed; raw capture was retained")
                    responses = []
                    for command in record["commands"]:  # type: ignore[union-attr]
                        responses.append({"command": command, "bytes": send_uart_command(serial_port, raw, command, args.response_seconds)})
                    soak_end = time.monotonic() + max(0.0, args.soak_seconds)
                    next_soak = time.monotonic()
                    while time.monotonic() < soak_end:
                        if time.monotonic() >= next_soak:
                            responses.append({"command": "soak:" + "perf", "bytes": send_uart_command(serial_port, raw, "perf", args.response_seconds)})
                            next_soak += max(0.05, args.soak_interval)
                        else:
                            read_window(serial_port, raw, 0.05)
                    uart_detail["responses"] = responses
                step("uart", "ok", uart_detail)
            except (OSError, RuntimeError) as exc:
                step("uart", "failed", f"{exc}; raw capture: {capture}")
                failed = True

    if not blocked and not failed and args.watchdog_test:
        if not args.watchdog_elf:
            step("watchdog-trigger", "failed", "--watchdog-elf is required")
            failed = True
        else:
            watchdog_elf = resolve(args.watchdog_elf, root)
            try:
                address = symbol_address(watchdog_elf, "g_watchdog_test_trigger") if watchdog_elf.is_file() else None
            except RuntimeError as exc:
                step("watchdog-trigger", "failed", str(exc))
                address = None
                failed = True
            if address is None:
                if not failed:
                    step("watchdog-trigger", "failed", "g_watchdog_test_trigger not found")
                    failed = True
            else:
                code, output = pyocd(root, args.target, "write32", hex(address), "0x57444754")
                step("watchdog-trigger", "ok" if code == 0 else "failed", {"address": hex(address), "output": output.strip()})
                failed |= code != 0
                if code == 0:
                    time.sleep(max(0.0, args.watchdog_wait_seconds))

    record["finished_at_utc"] = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    record["status"] = "blocked" if blocked else ("failed" if failed else "passed")
    record["hardware_evidence"] = not blocked and not failed and bool(args.port or args.readback or args.flash)
    metadata.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"G431 HIL: {record['status']}; metadata={metadata}")
    if capture.exists():
        print(f"G431 HIL: raw UART capture={capture}")
    if record["status"] == "blocked":
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
