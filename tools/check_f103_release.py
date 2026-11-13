#!/usr/bin/env python3
"""Validate the reproducible STM32F103 Keil release evidence."""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path


DEFAULT_LOG = Path(
    "examples/zhixianxunji/mishiduobao_f103/MDK-ARM/native-keil-ac6-build.log"
)
DEFAULT_MANIFEST = Path(
    "examples/zhixianxunji/mishiduobao_f103/MDK-ARM/release.sha256"
)
DEFAULT_MAX_FLASH = 49152
DEFAULT_MAX_RAM = 8192
PROGRAM_SIZE = re.compile(
    r"Program Size:\s*Code=(?P<code>\d+)\s+"
    r"RO-data=(?P<ro>\d+)\s+RW-data=(?P<rw>\d+)\s+"
    r"ZI-data=(?P<zi>\d+)"
)
BUILD_ERRORS = re.compile(r"(?P<errors>\d+)\s+Error\(s\)")


def parse_program_size(log_path: Path) -> tuple[int, int, int, int]:
    matches = PROGRAM_SIZE.findall(log_path.read_text(encoding="utf-8", errors="replace"))
    if not matches:
        raise ValueError(f"no Keil Program Size record in {log_path}")
    code, ro, rw, zi = (int(value) for value in matches[-1])
    return code, ro, rw, zi


def verify_build_summary(log_path: Path) -> None:
    matches = BUILD_ERRORS.findall(
        log_path.read_text(encoding="utf-8", errors="replace")
    )
    if not matches:
        raise ValueError(f"no Keil error summary in {log_path}")
    errors = int(matches[-1])
    if errors != 0:
        raise ValueError(f"Keil build reports {errors} error(s) in {log_path}")


def verify_manifest(root: Path, manifest_path: Path) -> None:
    checked = 0
    for line_number, raw_line in enumerate(
        manifest_path.read_text(encoding="utf-8").splitlines(), 1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split(maxsplit=1)
        if len(fields) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", fields[0]):
            raise ValueError(f"invalid checksum record at {manifest_path}:{line_number}")
        expected, name = fields
        artifact = Path(name.lstrip("*"))
        if not artifact.is_absolute():
            artifact = root / artifact
        if not artifact.is_file():
            raise ValueError(f"missing release artifact: {artifact}")
        actual = hashlib.sha256(artifact.read_bytes()).hexdigest()
        if actual.lower() != expected.lower():
            raise ValueError(
                f"hash mismatch for {artifact}: expected {expected}, got {actual}"
            )
        checked += 1
    if checked == 0:
        raise ValueError(f"checksum manifest is empty: {manifest_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--max-flash", type=int, default=DEFAULT_MAX_FLASH)
    parser.add_argument("--max-ram", type=int, default=DEFAULT_MAX_RAM)
    args = parser.parse_args()

    root = args.root.resolve()
    log_path = args.log if args.log.is_absolute() else root / args.log
    manifest_path = (
        args.manifest if args.manifest.is_absolute() else root / args.manifest
    )

    try:
        verify_build_summary(log_path)
        code, ro, rw, zi = parse_program_size(log_path)
        flash = code + ro + rw
        ram = rw + zi
        if flash > args.max_flash:
            raise ValueError(
                f"Flash {flash} B exceeds {args.max_flash} B "
                f"(Code={code}, RO-data={ro}, RW-data={rw})"
            )
        if ram > args.max_ram:
            raise ValueError(
                f"RAM {ram} B exceeds {args.max_ram} B "
                f"(RW-data={rw}, ZI-data={zi})"
            )
        verify_manifest(root, manifest_path)
    except (OSError, ValueError) as exc:
        print(f"F103 release-check: {exc}", file=sys.stderr)
        return 1

    print(
        f"F103 release-check: Flash {flash}/{args.max_flash} B, "
        f"RAM {ram}/{args.max_ram} B, hashes ok"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
