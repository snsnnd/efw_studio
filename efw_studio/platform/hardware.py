"""Safe hardware operation contracts and CMSIS-DAP provider primitives."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .providers import ArtifactRef, ProviderReport


@dataclass(frozen=True)
class HardwareAuthorization:
    """Explicit acknowledgement required before a destructive hardware action."""

    allow_destructive: bool
    reason: str


@dataclass(frozen=True)
class CommandPlan:
    """Tokenized command plan; never a shell command string."""

    argv: tuple[str, ...]
    cwd: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    timeout: float = 60.0
    destructive: bool = False
    artifacts: tuple[ArtifactRef, ...] = ()
    # A destructive flash plan must stay bound to the probe selected during
    # preflight. Non-flash plans leave this unset for compatibility.
    probe_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        payload = {
            "argv": list(self.argv),
            "cwd": self.cwd,
            "env": dict(self.env),
            "timeout": self.timeout,
            "destructive": self.destructive,
            "artifacts": [item.as_dict() for item in self.artifacts],
        }
        if self.probe_id:
            payload["probe_id"] = self.probe_id
        return payload


def _artifact_facts(path: Path) -> dict[str, object]:
    """Return reproducible facts for an artifact without changing it."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"path": str(path), "size": size, "sha256": digest.hexdigest()}


def validate_artifact(path: Path, *, root: Path | None = None, formats: tuple[str, ...] = ()) -> ProviderReport | None:
    """Validate an artifact path and optionally constrain it to a project root.

    ``None`` means valid.  The helper intentionally checks only immutable local
    facts; it never compares or writes a release manifest.
    """
    try:
        resolved = path.resolve()
    except OSError as error:
        return ProviderReport(False, "invalid-artifact", "artifact", f"无法解析产物路径：{error}", "NOT_FOUND")
    if root is not None:
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            return ProviderReport(False, "invalid-artifact", "artifact", "产物必须位于项目目录内", "PATH")
    if not resolved.is_file():
        return ProviderReport(False, "missing-artifact", "artifact", f"产物不存在：{path}", "NOT_FOUND")
    if formats and resolved.suffix.lower().lstrip(".") not in {item.lower().lstrip(".") for item in formats}:
        return ProviderReport(False, "invalid-artifact", "artifact", f"产物格式不匹配：{resolved.suffix or '<无扩展名>'}", "FORMAT")
    try:
        facts = _artifact_facts(resolved)
    except OSError as error:
        return ProviderReport(False, "invalid-artifact", "artifact", f"无法读取产物：{error}", "READ")
    return ProviderReport(True, "ready", "artifact", "产物可用", data=facts)


class PyOcdFlashProvider:
    """CMSIS-DAP flash provider with explicit discovery and authorization gates."""

    id = "pyocd"
    status = "implemented"

    def _executable(self) -> str | None:
        # Prefer the native Windows executable when the service is launched
        # from WSL; the WSL pyOCD process cannot see a Windows USB HID probe.
        return shutil.which("pyocd.exe") or shutil.which("pyocd")

    def _target(self, model: Mapping[str, object]) -> str | ProviderReport:
        """Resolve declared identities without guessing an MCU or its flash size.

        CubeMX's G431 family spelling is safe only with the explicit RB profile.
        Other profiles retain their explicit canonical pyOCD target identifiers;
        this provider does not maintain a catalog of all pyOCD targets.
        """
        platform = model.get("platform")
        platform = platform if isinstance(platform, Mapping) else {}
        g431 = "stm32g431rbtx"
        profile = platform.get("profile")
        aliases = {g431: g431, "stm32g431rbt6": g431}
        if profile == g431:
            aliases["stm32g431r(6-8-b)tx"] = g431
        targets = []
        for key in ("device", "target"):
            value = platform.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                return ProviderReport(False, "blocked", self.id, f"platform.{key} 必须是非空目标字符串", "TARGET")
            value = value.strip().lower()
            target = aliases.get(value, value)
            if not re.fullmatch(r"[a-z0-9][a-z0-9_]*", target) or (profile == g431 and target != g431):
                return ProviderReport(False, "blocked", self.id, f"未知或不匹配的烧录目标：{value}", "TARGET")
            # An explicit non-G431 profile must not be paired with a G431
            # device alias. Without this check, a stale/mismatched efw.json
            # could silently redirect a flash plan to the G431 target.
            if profile and profile != g431 and target == g431:
                return ProviderReport(False, "blocked", self.id, f"目标 profile 与烧录目标不匹配：{profile}/{value}", "TARGET")
            targets.append(target)
        if not targets and profile == g431:
            targets.append(g431)
        if not targets or len(set(targets)) != 1:
            return ProviderReport(False, "blocked", self.id, "缺少或冲突的烧录目标声明", "TARGET")
        return targets[0]

    @staticmethod
    def _probe_records(output: str) -> list[dict[str, str]]:
        """Parse current pyOCD table output, with JSON compatibility for older wrappers."""
        try:
            discovery = json.loads(output)
        except (ValueError, TypeError):
            discovery = None
        if isinstance(discovery, Mapping):
            probes = discovery.get("probes")
            if isinstance(probes, list):
                return [
                    {"unique_id": item["unique_id"]}
                    for item in probes
                    if isinstance(item, Mapping)
                    and isinstance(item.get("unique_id"), str)
                    and item["unique_id"].strip()
                ]
        records: list[dict[str, str]] = []
        ansi = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
        for raw in output.splitlines():
            line = ansi.sub("", raw)
            if "|" in line:
                cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            else:
                cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip())]
            if len(cells) < 3 or not re.fullmatch(r"\d+", cells[0]):
                continue
            unique_id = cells[2]
            if unique_id and unique_id.lower() != "unique id":
                records.append({"unique_id": unique_id})
        return records

    def probe(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        target = self._target(model)
        if isinstance(target, ProviderReport):
            return target
        executable = self._executable()
        if executable is None:
            return ProviderReport(False, "tooling-missing", self.id, "未找到 pyocd", "TOOLING")
        try:
            result = subprocess.run(
                [executable, "list", "-p"], cwd=root, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", timeout=15, check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return ProviderReport(False, "blocked", self.id, f"pyocd 探针发现失败：{error}", "DEVICE")
        output = result.stdout or ""
        probes = self._probe_records(output)
        if result.returncode != 0 or not probes:
            return ProviderReport(False, "blocked", self.id, "未发现可确认的 CMSIS-DAP 探针；未执行烧录", "DEVICE", {"output": output})
        if len(probes) != 1:
            return ProviderReport(False, "blocked", self.id, "发现多个探针，无法唯一确定烧录设备；未执行烧录", "DEVICE", {"output": output})
        probe = probes[0]
        if not isinstance(probe.get("unique_id"), str) or not probe["unique_id"].strip():
            return ProviderReport(False, "blocked", self.id, "无法确认探针身份；未执行烧录", "DEVICE", {"output": output})
        return ProviderReport(True, "ready", self.id, "已发现唯一探针", data={"output": output, "target": target, "probe_id": probe["unique_id"]})

    def preflight(self, root: Path, model: Mapping[str, object], artifact: Path) -> ProviderReport:
        artifact_report = validate_artifact(artifact, root=root, formats=("bin", "hex", "elf"))
        if artifact_report is not None and not artifact_report.ok:
            return artifact_report
        probe = self.probe(root, model)
        if not probe.ok:
            return probe
        return ProviderReport(
            True,
            "ready",
            self.id,
            "烧录前置条件满足",
            data={
                "artifact": artifact_report.data if artifact_report else {},
                "probe_id": probe.data.get("probe_id"),
                "target": probe.data.get("target"),
            },
        )

    def plan(self, root: Path, model: Mapping[str, object], artifact: Path,
             probe_id: str | None = None) -> CommandPlan | ProviderReport:
        target = self._target(model)
        if isinstance(target, ProviderReport):
            return target
        executable = self._executable()
        if executable is None:
            return ProviderReport(False, "tooling-missing", self.id, "未找到 pyocd", "TOOLING")
        artifact_report = validate_artifact(artifact, root=root, formats=("bin", "hex", "elf"))
        if artifact_report is not None and not artifact_report.ok:
            return artifact_report
        return CommandPlan(
            argv=(executable, "load", "-t", target, "-u", probe_id, str(artifact.resolve()))
            if probe_id else (executable, "load", "-t", target, str(artifact.resolve())),
            cwd=str(root),
            destructive=True,
            probe_id=probe_id,
        )

    def execute(self, plan: CommandPlan, authorization: HardwareAuthorization) -> ProviderReport:
        if not authorization.allow_destructive or not authorization.reason.strip():
            return ProviderReport(False, "blocked", self.id, "烧录需要显式硬件授权", "AUTHORIZATION")
        if plan.destructive and not plan.probe_id:
            return ProviderReport(False, "blocked", self.id, "烧录计划未绑定唯一探针", "DEVICE")
        try:
            result = subprocess.run(
                list(plan.argv), cwd=plan.cwd, env={**os.environ, **plan.env},
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", timeout=plan.timeout, check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return ProviderReport(False, "failed", self.id, f"烧录执行失败：{error}", "FLASH", {"authorization": authorization.reason})
        return ProviderReport(
            result.returncode == 0,
            "passed" if result.returncode == 0 else "failed",
            self.id,
            "烧录完成" if result.returncode == 0 else "烧录失败",
            "" if result.returncode == 0 else "FLASH",
            {"output": result.stdout or "", "authorization": authorization.reason},
        )


class GdbDebugProvider:
    """GDB session planner; it never flashes or starts a server implicitly."""

    id = "arm_gdb"
    status = "implemented"

    def probe(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        gdb = shutil.which("arm-none-eabi-gdb") or shutil.which("arm-none-eabi-gdb.exe")
        if gdb is None:
            return ProviderReport(False, "tooling-missing", self.id, "未找到 arm-none-eabi-gdb", "TOOLING")
        return ProviderReport(True, "ready", self.id, "GDB 可用", data={"gdb": gdb})

    def plan(self, root: Path, model: Mapping[str, object], elf: Path) -> CommandPlan | ProviderReport:
        gdb = shutil.which("arm-none-eabi-gdb") or shutil.which("arm-none-eabi-gdb.exe")
        if gdb is None:
            return ProviderReport(False, "tooling-missing", self.id, "未找到 arm-none-eabi-gdb", "TOOLING")
        artifact_report = validate_artifact(elf, root=root, formats=("elf",))
        if artifact_report is not None and not artifact_report.ok:
            return artifact_report
        return CommandPlan(argv=(gdb, str(elf.resolve())), cwd=str(root), destructive=False)


__all__ = [
    "CommandPlan",
    "GdbDebugProvider",
    "HardwareAuthorization",
    "PyOcdFlashProvider",
    "validate_artifact",
]
