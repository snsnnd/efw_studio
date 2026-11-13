#!/usr/bin/env python3
"""Build an isolated ordinary G431 image and audit it against release.sha256.

This tool deliberately does not update the protected release manifest.  Use
``--write-candidate`` when a separate, reviewable candidate manifest is wanted.
The report combines the source fingerprint, expanded Make flags, tool version,
and artifact hashes so a manifest mismatch is not mistaken for a release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path


TARGET_REL = Path("examples/stm32_g431_cmd_demo")
DEFAULT_MANIFEST = TARGET_REL / "release.sha256"
ARTIFACT_NAMES = ("efw_g431_cmd_demo.elf", "efw_g431_cmd_demo.bin", "efw_g431_cmd_demo.hex")
MAKE_ASSIGNMENT = re.compile(r"^(?P<name>DEFINES|CFLAGS|LDFLAGS)\s*[:?+]?=\s*(?P<value>.*)$")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(command: list[str], cwd: Path, *, capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
    )


def parse_manifest(path: Path) -> dict[str, str]:
    records: dict[str, str] = {}
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split(maxsplit=1)
        if len(fields) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", fields[0]):
            raise ValueError(f"invalid manifest record at {path}:{line_number}")
        records[fields[1].lstrip("*")] = fields[0].lower()
    if not records:
        raise ValueError(f"empty manifest: {path}")
    return records


def source_files(root: Path, target: Path) -> list[Path]:
    files = [target / "Makefile", target / "STM32G431RBT6.ld", target / "stm32g4xx_hal_conf.h"]
    files.extend(sorted((target / "Core").rglob("*")))
    files.extend(sorted((target / "Drivers").rglob("*")))
    files.extend(sorted((root / "efw" / "include").rglob("*")))
    files.extend(sorted((root / "efw" / "src").rglob("*")))
    return [path for path in files if path.is_file()]


def source_fingerprint(root: Path, target: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    files = source_files(root, target)
    for path in files:
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        data = path.read_bytes()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest(), len(files)


def expanded_flags(target: Path, build_dir: Path) -> dict[str, str]:
    result = run(
        ["make", "--no-print-directory", "-pn", f"BUILD={build_dir}", "PROJECT=efw_g431_cmd_demo"],
        target,
    )
    if result.returncode != 0:
        raise RuntimeError(f"make -pn failed:\n{result.stdout}")
    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        match = MAKE_ASSIGNMENT.match(line)
        if match and match.group("name") not in values:
            values[match.group("name")] = match.group("value").strip()
    return values


def relative_manifest_name(path: Path, manifest_path: Path) -> str:
    try:
        return path.relative_to(manifest_path.parent).as_posix()
    except ValueError:
        return os.fspath(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--build-dir", type=Path, help="isolated build directory (default: target/.audit/g431-ordinary)")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--write-candidate", type=Path, metavar="PATH", help="write a candidate manifest; never writes release.sha256")
    parser.add_argument("--json-report", type=Path, help="also write the report as JSON")
    args = parser.parse_args()

    root = args.root.resolve()
    target = root / TARGET_REL
    build_dir = args.build_dir or (target / ".audit" / "g431-ordinary")
    if not build_dir.is_absolute():
        build_dir = target / build_dir
    build_dir = build_dir.resolve()
    manifest = args.manifest if args.manifest.is_absolute() else root / args.manifest
    manifest = manifest.resolve()

    build_dir.mkdir(parents=True, exist_ok=True)
    command = [
        "make",
        "--no-print-directory",
        f"BUILD={build_dir}",
        "PROJECT=efw_g431_cmd_demo",
        "all",
        "undefined-check",
        "ordinary-symbol-check",
    ]
    build_result = run(command, target)
    if build_result.stdout:
        print(build_result.stdout, end="")
    if build_result.returncode != 0:
        print("G431 release audit: isolated build failed", file=sys.stderr)
        return build_result.returncode or 1

    try:
        protected = parse_manifest(manifest)
        fingerprint, file_count = source_fingerprint(root, target)
        flags = expanded_flags(target, build_dir)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"G431 release audit: {exc}", file=sys.stderr)
        return 1

    artifacts: dict[str, dict[str, str]] = {}
    for name in ARTIFACT_NAMES:
        artifact = build_dir / name
        if not artifact.is_file():
            print(f"G431 release audit: missing artifact: {artifact}", file=sys.stderr)
            return 1
        artifacts[name] = {
            "path": str(artifact),
            "sha256": sha256(artifact),
        }

    comparisons: list[dict[str, str]] = []
    for name, record in artifacts.items():
        expected_name = f"build/{name}"
        expected = protected.get(expected_name)
        comparisons.append(
            {
                "artifact": name,
                "expected_path": expected_name,
                "expected_sha256": expected or "missing",
                "actual_sha256": record["sha256"],
                "result": "match" if expected == record["sha256"] else "mismatch",
            }
        )
    matches = all(item["result"] == "match" for item in comparisons)

    report = {
        "target": str(target),
        "build_dir": str(build_dir),
        "manifest": str(manifest),
        "build_command": command,
        "compiler": run(["arm-none-eabi-gcc", "--version"], target).stdout.splitlines()[0],
        "source_file_count": file_count,
        "source_fingerprint_sha256": fingerprint,
        "make_flags": flags,
        "artifacts": artifacts,
        "manifest_comparison": comparisons,
        "protected_manifest_match": matches,
    }

    print(f"G431 release audit: source fingerprint {fingerprint} ({file_count} files)")
    print(f"G431 release audit: compiler {report['compiler']}")
    for key in ("DEFINES", "CFLAGS", "LDFLAGS"):
        print(f"G431 release audit: {key}={flags.get(key, '<not reported>')}")
    for item in comparisons:
        print(
            f"G431 release audit: {item['artifact']} {item['result']} "
            f"actual={item['actual_sha256']} expected={item['expected_sha256']}"
        )
    print(
        "G431 release audit: protected manifest "
        + ("matches" if matches else "does not match; release.sha256 was not changed")
    )

    if args.write_candidate:
        candidate = args.write_candidate if args.write_candidate.is_absolute() else root / args.write_candidate
        candidate = candidate.resolve()
        candidate.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"{record['sha256']}  {relative_manifest_name(Path(record['path']), candidate)}"
            for record in artifacts.values()
        ]
        candidate.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"G431 release audit: wrote candidate manifest {candidate}")

    if args.json_report:
        report_path = args.json_report if args.json_report.is_absolute() else root / args.json_report
        report_path = report_path.resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"G431 release audit: wrote report {report_path}")

    return 0 if matches else 2


if __name__ == "__main__":
    raise SystemExit(main())
