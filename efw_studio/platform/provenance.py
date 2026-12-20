"""Read-only artifact and release provenance helpers."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


_HASH_LINE = re.compile(r"^(?P<digest>[0-9a-fA-F]{64})\s+(?P<path>.+?)\s*$")


@dataclass(frozen=True)
class ManifestComparison:
    artifact: str
    expected_sha256: str | None
    actual_sha256: str | None
    result: str

    def as_dict(self) -> dict[str, object]:
        return {
            "artifact": self.artifact,
            "expected_sha256": self.expected_sha256 or "missing",
            "actual_sha256": self.actual_sha256 or "missing",
            "result": self.result,
        }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_sha256_manifest(path: Path) -> dict[str, str]:
    records: dict[str, str] = {}
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _HASH_LINE.fullmatch(line)
        if match is None:
            raise ValueError(f"invalid manifest record at {path}:{line_number}")
        records[match.group("path").lstrip("*")] = match.group("digest").lower()
    if not records:
        raise ValueError(f"empty manifest: {path}")
    return records


def g431_source_files(root: Path, target: Path) -> list[Path]:
    files = [target / "Makefile", target / "STM32G431RBT6.ld", target / "stm32g4xx_hal_conf.h"]
    files.extend(sorted((target / "Core").rglob("*")))
    files.extend(sorted((target / "Drivers").rglob("*")))
    files.extend(sorted((root / "efw" / "include").rglob("*")))
    files.extend(sorted((root / "efw" / "src").rglob("*")))
    return [path for path in files if path.is_file()]


def source_fingerprint(root: Path, files: list[Path]) -> tuple[str, int]:
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(root).as_posix().encode("utf-8")
        data = path.read_bytes()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest(), len(files)


def compare_manifest(
    manifest: Mapping[str, str],
    artifacts: Mapping[str, tuple[str, str | None]],
) -> tuple[ManifestComparison, ...]:
    comparisons: list[ManifestComparison] = []
    for name, (manifest_name, actual) in artifacts.items():
        expected = manifest.get(manifest_name)
        comparisons.append(ManifestComparison(
            artifact=name,
            expected_sha256=expected,
            actual_sha256=actual,
            result="match" if expected and actual and expected == actual else "mismatch",
        ))
    return tuple(comparisons)


def gate_status(comparisons: tuple[ManifestComparison, ...]) -> str:
    return "verified" if comparisons and all(item.result == "match" for item in comparisons) else "candidate"


__all__ = [
    "ManifestComparison",
    "compare_manifest",
    "gate_status",
    "g431_source_files",
    "parse_sha256_manifest",
    "sha256_file",
    "source_fingerprint",
]
