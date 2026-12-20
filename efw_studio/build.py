"""v2 宿主构建：工具链检查、CMake 预检与输出诊断解析。"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from efw_studio.compiler.schema import load_schema
from efw_studio.fsutil import ServiceError
from efw_studio.platform import (
    backend_registry,
    provider_metadata,
    resolve_backend,
    resolve_target,
)
from efw_studio.studio.v2_generate import artifact_mismatches, current_fingerprint, read_manifest

_GCC = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?:(?P<col>\d+):)?\s*"
    r"(?P<sev>fatal error|error|warning|note):\s*(?P<msg>.+)$"
)
_MSVC = re.compile(
    r"^(?P<file>.+?)\((?P<line>\d+)(?:,(?P<col>\d+))?\)\s*:\s*"
    r"(?P<sev>error|warning|note)\s*(?P<code>[A-Z]+\d+)?\s*:\s*(?P<msg>.+)$"
)
_CMAKE = re.compile(r"^CMake (?:Error|Warning) at (?P<file>.+?):(?P<line>\d+).*$")
_LINKER = re.compile(r"^(?:ld(?:\.exe)?|link(?:\.exe)?):.*|.*undefined reference to.*$")


def build_variant_metadata(variant: str | None) -> dict:
    """Expose a provider-selected variant without introducing RPC overrides.

    BuildPlan supplies the active identity; the model schema owns the public
    variant choices. Providers without variant support retain their old payloads.
    """
    if not variant:
        return {}
    choices = load_schema("blueprint-v2")["$defs"]["build"]["properties"]["variant"]["enum"]
    return {"variant": variant, "available_variants": list(choices)}


def efw_root() -> Path:
    return Path(__file__).resolve().parents[1] / "efw"


def _relative(value: str, root: Path) -> str:
    text = value.strip().replace("\\", "/")
    if not text:
        return ""
    for root_value in (str(root), str(root.resolve())):
        root_text = root_value.replace("\\", "/").rstrip("/")
        if root_text and text.lower().startswith(f"{root_text.lower()}/"):
            return text[len(root_text) + 1:]
    candidate = Path(text)
    try:
        if candidate.is_absolute():
            return candidate.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        pass
    return text[2:] if text.startswith("./") else text


def _record(
    *,
    file: str,
    line: int | None,
    column: int | None,
    severity: str,
    message: str,
    code: str | None,
    source: str,
    raw: str,
) -> dict:
    return {
        "file": file,
        "line": line,
        "column": column,
        "severity": severity,
        "message": message,
        "code": code,
        "source": source,
        "raw": raw,
    }


def parse_build_diagnostics(lines: list[str], root: Path) -> list[dict]:
    """把 cmake/gcc/clang/msvc/linker 输出解析为结构化诊断。"""
    records: list[dict] = []
    for raw in lines:
        text = raw.rstrip("\r\n")
        match = _GCC.match(text) or _MSVC.match(text)
        if match:
            severity = match.group("sev")
            severity = "error" if severity.startswith("fatal") else severity
            records.append(
                _record(
                    file=_relative(match.group("file"), root),
                    line=int(match.group("line")),
                    column=int(match.group("col")) if match.group("col") else None,
                    severity=severity,
                    message=match.group("msg").strip(),
                    code=match.groupdict().get("code"),
                    source="compiler",
                    raw=text,
                )
            )
            continue
        match = _CMAKE.match(text)
        if match:
            records.append(
                _record(
                    file=_relative(match.group("file"), root),
                    line=int(match.group("line")),
                    column=None,
                    severity="error" if "Error" in text else "warning",
                    message=text,
                    code=None,
                    source="cmake",
                    raw=text,
                )
            )
            continue
        if _LINKER.match(text):
            records.append(
                _record(
                    file="",
                    line=None,
                    column=None,
                    severity="error",
                    message=text,
                    code=None,
                    source="linker",
                    raw=text,
                )
            )
    seen: set[tuple] = set()
    unique: list[dict] = []
    for item in records:
        key = (item["file"], item["line"], item["column"], item["severity"], item["message"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def summarize(diagnostics: list[dict]) -> dict:
    return {
        "errors": sum(item["severity"] == "error" for item in diagnostics),
        "warnings": sum(item["severity"] == "warning" for item in diagnostics),
        "infos": sum(item["severity"] == "info" for item in diagnostics),
    }


def _check(checks: list[dict], ident: str, ok: bool, message: str, hint: str = "", severity: str | None = None) -> None:
    status = "ok" if ok else (severity or "error")
    checks.append({"id": ident, "status": status, "severity": status, "message": message, "hint": hint})


def _manifest_checks(root: Path, checks: list[dict]) -> None:
    manifest = read_manifest(root)
    manifest_path = root / "efw.lock"
    if not manifest:
        if manifest_path.exists():
            _check(checks, "generated.lock", False, "efw.lock 无法解析", "重新执行生成提交")
        else:
            checks.append({
                "id": "generated.lock", "status": "warning", "severity": "warning",
                "message": "没有 efw.lock：无法证明 generated/ 与当前模型一致",
                "hint": "在 Studio 重新提交生成后会写入生成清单",
            })
        return
    _check(checks, "generated.lock", True, "efw.lock 可解析")
    expected = manifest.get("input_fingerprint")
    try:
        actual = current_fingerprint(root)
    except (OSError, ValueError, ServiceError) as error:
        actual = None
        _check(checks, "generated.fingerprint", False, f"无法计算当前生成指纹：{error}", "修复模型/源码后重新检查")
    else:
        _check(
            checks,
            "generated.fingerprint",
            bool(expected) and expected == actual,
            "generated/ 与当前模型和源码一致" if expected == actual else "generated/ 已过期",
            "重新执行“生成预览 → 提交生成”",
        )
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        _check(checks, "generated.artifacts", False, "efw.lock 缺少 artifacts 清单", "重新提交生成")
        return
    missing, changed = artifact_mismatches(root, manifest)
    _check(
        checks,
        "generated.artifacts",
        not missing and not changed,
        "生成文件与清单一致" if not missing and not changed else f"缺失 {missing or '-'}；摘要不符 {changed or '-'}",
        "重新提交生成；不要手改 generated/",
    )
    declared = set(artifacts)
    unknown = sorted(
        path.relative_to(root).as_posix()
        for path in (root / "generated").rglob("*")
        if path.is_file() and path.relative_to(root).as_posix() not in declared
    )
    if unknown:
        checks.append({
            "id": "generated.unknown", "status": "warning", "severity": "warning",
            "message": f"generated/ 存在未声明文件：{', '.join(unknown[:5])}",
            "hint": "确认来源后手工清理；Studio 不会删除未知文件",
        })


# Compatibility exports: the implementation now belongs to the STM32 backend.
from efw_studio.platform.stm32 import discover_keil, inspect_uvprojx  # noqa: E402,F401


def doctor(path: str) -> dict:
    """检查项目、EFW 与构建工具；不写盘。"""
    root = Path(path).expanduser().resolve()
    manifest = root / "efw.json"
    if not manifest.is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    try:
        model = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ServiceError("BAD_MODEL", f"efw.json 无法读取：{error}") from error
    if not isinstance(model, dict):
        raise ServiceError("BAD_MODEL", "efw.json 顶层必须是对象")
    platform = model.get("platform") if isinstance(model.get("platform"), dict) else {}
    build = model.get("build") if isinstance(model.get("build"), dict) else {}
    kind = str(platform.get("kind") or "host")
    resolution = resolve_target(model) if isinstance(platform.get("profile"), str) else None
    backend = resolve_backend(model) if resolution is not None and resolution.ok else None
    backend_id = resolution.backend if resolution is not None else str(build.get("backend") or "")
    if backend is None and isinstance(platform.get("kind"), str) and backend_id:
        backend = backend_registry().for_kind_backend(str(platform["kind"]), backend_id)
    if backend is None:
        backend = backend_registry().for_kind(kind)
    resources = backend.resources.load(root, model) if backend is not None else None
    toolchain_report = backend.toolchain.inspect(root, model) if backend is not None and backend.toolchain is not None else None
    version = model.get("version")
    checks: list[dict] = []
    _check(checks, "model.version", version == 2, "工程是 v2" if version == 2 else f"工程版本是 {version!r}，需要迁移")
    backend_ok = resolution.ok if resolution is not None else backend is not None
    _check(checks, "build.backend", backend_ok, f"backend={backend_id}", "选择与 target profile 匹配的 build.backend")
    if resolution is not None and not resolution.ok:
        _check(checks, "target.profile", False, resolution.reason, "选择已注册的目标 profile/backend 组合")
    efw = efw_root()
    _check(checks, "efw.source", (efw / "include" / "efw" / "efw.h").is_file(), f"EFW_ROOT={efw}")
    cmake = (
        toolchain_report.data.get("cmake")
        if toolchain_report is not None and isinstance(toolchain_report.data.get("cmake"), str)
        else shutil.which("cmake")
    )
    keil_info: dict = {}
    doctor_hook = getattr(backend.build, "doctor_checks", None) if backend is not None else None
    if doctor_hook is not None:
        keil_info = dict(doctor_hook(root, model, build, platform, checks, _check) or {})
    else:
        checks.append({"id": "toolchain.cmake", "status": "skipped", "severity": "skipped",
                       "message": "该目标未提供 Studio 构建检查", "hint": ""})
        checks.append({"id": "toolchain.compiler", "status": "skipped", "severity": "skipped",
                       "message": "该目标未提供 Studio 构建检查", "hint": ""})
        checks.append({"id": "generated.entry", "status": "skipped", "severity": "skipped",
                       "message": "该目标不生成宿主入口", "hint": ""})
    external_project = bool(platform.get("external_project")) and backend is not None and backend.build is not None and not getattr(backend.build, "managed_by_studio", True)
    if external_project and backend is not None and backend.build is not None:
        preflight = backend.build.preflight(root, model)
        _check(
            checks,
            "target.external_project",
            preflight.ok,
            preflight.message,
            "安装 G431 GNU Make/ARM GNU 工具链并确认 project_dir" if not preflight.ok else "",
        )
        provenance = getattr(backend.build, "provenance", None)
        if callable(provenance):
            report = provenance(root, model)
            checks.append({
                "id": "target.provenance",
                "status": "ok" if report.status == "verified" else "warning",
                "severity": "ok" if report.status == "verified" else "warning",
                "message": report.message,
                "hint": "release gate 仍需在 target.flash 前通过" if report.status != "verified" else "",
            })
    if backend is not None and backend.supports("build") and not external_project:
        _manifest_checks(root, checks)
    diagnostics = [
        _record(
            file="",
            line=None,
            column=None,
            severity=item["severity"] if item["severity"] in ("error", "warning") else "info",
            message=item["message"],
            code=None,
            source="build",
            raw=item["message"],
        )
        for item in checks
        if item["status"] in ("error", "warning")
    ]
    return {
        "ok": not any(item["status"] == "error" for item in checks),
        "platform": {
            "kind": kind, "profile": platform.get("profile"), "backend": backend_id,
            **({"project_file": keil_info.get("project_file"), "target": keil_info.get("target"),
                "compiler": keil_info.get("compiler")} if keil_info else {}),
        },
        "target": (
            {"profile": resolution.target.as_dict(), "providers": backend.provider_metadata() if backend is not None else provider_metadata(resolution.target),
             "capabilities": backend.capability_report().as_dict() if backend is not None else None,
             "resources": resources.as_dict() if resources is not None else None}
            if resolution is not None and resolution.target is not None else None
        ),
        "tools": {
            "cmake": cmake, "efw_root": str(efw),
            **({"uv4": keil_info.get("uv4"), "armclang": keil_info.get("armclang"),
                "keil_packs": keil_info.get("packs")} if keil_info else {}),
        },
        "checks": checks,
        "diagnostics": diagnostics,
    }
