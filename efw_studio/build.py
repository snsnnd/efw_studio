"""v2 宿主构建：工具链检查、CMake 预检与输出诊断解析。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from efw_studio.fsutil import ServiceError
from efw_studio.studio.v2_generate import current_fingerprint, read_manifest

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


def _local_path(value: str, base: Path | None = None) -> Path:
    """把 Windows 路径转成当前 WSL 可检查的路径；原生 Windows 保持原样。"""
    text = value.strip()
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", text)
    if match and os.name != "nt":
        return Path(f"/mnt/{match.group(1).lower()}/{match.group(2).replace('\\', '/')}")
    path = Path(text).expanduser()
    if not path.is_absolute() and base is not None:
        return base / path
    return path


def _first_file(candidates: list[Path]) -> Path | None:
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _tool_version(executable: Path) -> str | None:
    try:
        result = subprocess.run(
            [str(executable), "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=10, check=False, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (result.stdout or "") + (result.stderr or "")
    match = re.search(r"Arm Compiler for Embedded\s+([0-9.]+)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line[:80] or None


def discover_keil() -> dict:
    uv4_candidates = [
        *([_local_path(os.environ["EFW_UV4"])] if os.environ.get("EFW_UV4") else []),
        Path(shutil.which("UV4") or ""),
        _local_path("D:/stm32/Keil/UV4/UV4.exe"),
        _local_path("C:/Keil_v5/UV4/UV4.exe"),
    ]
    uv4 = _first_file([path for path in uv4_candidates if str(path)])
    arm_candidates: list[Path] = []
    env_arm = os.environ.get("EFW_ARMCLANG")
    if env_arm:
        arm_candidates.append(_local_path(env_arm))
    if uv4 is not None:
        arm_candidates.append(uv4.parents[1] / "ARM" / "ARMCLANG" / "bin" / "armclang.exe")
    which_arm = shutil.which("armclang") or shutil.which("armclang.exe")
    if which_arm:
        arm_candidates.append(Path(which_arm))
    armclang = _first_file(arm_candidates)
    pack_candidates: list[Path] = []
    env_packs = os.environ.get("EFW_KEIL_PACKS")
    if env_packs:
        pack_candidates.append(_local_path(env_packs))
    if uv4 is not None:
        pack_candidates.append(uv4.parents[2] / "Packages")
    pack_candidates.append(_local_path("C:/Keil_v5/ARM/PACK"))
    if os.environ.get("LOCALAPPDATA"):
        pack_candidates.append(_local_path(os.environ["LOCALAPPDATA"] + "/Arm/Packs"))
    packs = next((path for path in pack_candidates if path.is_dir()), None)
    return {
        "uv4": uv4,
        "armclang": armclang,
        "armclang_version": _tool_version(armclang) if armclang else None,
        "packs": packs,
    }


def inspect_uvprojx(path: Path) -> dict:
    """只读解析 Keil uvprojx 的目标、编译器与源文件清单。"""
    tree = ET.parse(path)
    root = tree.getroot()
    targets: list[dict] = []
    for target in root.findall(".//Targets/Target"):
        include_text = ";".join(
            item.text.strip() for item in target.findall(".//IncludePath")
            if item.text and item.text.strip()
        )
        target_data = {
            "name": target.findtext("TargetName") or "",
            "toolset": target.findtext("ToolsetName") or "",
            "uac6": (target.findtext(".//uAC6") or "").strip() == "1",
            "pcc_used": target.findtext(".//pCCUsed") or "",
            "device": target.findtext(".//Device") or "",
            "pack_id": target.findtext(".//PackID") or "",
            "include_paths": [item.strip() for item in include_text.split(";") if item.strip()],
            "files": [item.text.strip() for item in target.findall(".//FilePath") if item.text],
            "output_directory": target.findtext(".//OutputDirectory") or "",
            "output_name": target.findtext(".//OutputName") or "",
            "create_hex": (target.findtext(".//CreateHexFile") or "").strip() == "1",
        }
        targets.append(target_data)
    return {"path": str(path), "targets": targets}


def _keil_checks(root: Path, model: dict, build: dict, platform: dict, checks: list[dict]) -> dict:
    project_value = build.get("project_file") or platform.get("keil_project")
    project_path = _local_path(str(project_value), root) if project_value else None
    project_ok = bool(project_path and project_path.is_file())
    _check(checks, "stm32.keil_project", project_ok, f"Keil 工程 {project_value or '-'}", "由 CubeMX/Keil 生成 .uvprojx")
    ioc = platform.get("ioc")
    _check(checks, "stm32.ioc", isinstance(ioc, str) and (root / ioc).is_file(), f"CubeMX 工程 {ioc or '-'}")
    if not project_ok or project_path is None:
        return {"project_file": project_value, "target": None, "compiler": None}
    try:
        inspected = inspect_uvprojx(project_path)
    except (OSError, ET.ParseError) as error:
        _check(checks, "stm32.keil_target", False, f"uvprojx 无法解析：{error}", "重新生成 Keil 工程")
        return {"project_file": project_value, "target": None, "compiler": None}
    targets = inspected["targets"]
    configuration = build.get("configuration")
    selected = next((item for item in targets if configuration and item["name"] == configuration), None)
    if selected is None and configuration is None and len(targets) == 1:
        selected = targets[0]
    _check(
        checks, "stm32.keil_target", selected is not None,
        f"Target {selected['name'] if selected else (configuration or '未选择')}",
        "在 efw.json build.configuration 指定真实 Target",
    )
    if selected is None:
        return {"project_file": project_value, "target": None, "compiler": None}

    keil = discover_keil()
    _check(checks, "stm32.keil_uv4", keil["uv4"] is not None, f"UV4 {keil['uv4'] or '未找到'}", "安装 Keil MDK 或设置 EFW_UV4")
    explicit_compiler = str(build.get("compiler_id") or "")
    compiler_ok = bool(selected["uac6"] and keil["armclang"] is not None)
    _check(
        checks, "stm32.keil_compiler", compiler_ok,
        f"ARMCLANG {keil['armclang_version'] or keil['armclang'] or '未找到'}；uAC6={selected['uac6']}",
        "使用 Arm Compiler 6（uAC6=1）并安装 armclang；不要依赖 pCCUsed",
    )
    if explicit_compiler and selected["uac6"] and explicit_compiler != "keil_ac6":
        _check(checks, "stm32.keil_compiler_id", False, f"build.compiler_id={explicit_compiler}", "STM32 AC6 工程应为 keil_ac6")
    pack_id = selected["pack_id"]
    pack_found = False
    if keil["packs"] is not None and pack_id:
        parts = pack_id.split(".")
        if len(parts) >= 3:
            vendor, name, version = parts[0], parts[1], ".".join(parts[2:])
            pack_found = (keil["packs"] / vendor / name / version).is_dir()
    if pack_id:
        _check(
            checks, "stm32.keil_pack", pack_found,
            f"Pack {pack_id}",
            "安装对应的 Keil Device Family Pack；doctor 不修改 Pack 目录",
            severity="warning" if keil["packs"] is None else None,
        )
    if model.get("version") == 2:
        sources = {Path(item.replace("\\", "/")).name for item in selected["files"]}
        include_text = " ".join(selected["include_paths"]).replace("\\", "/")
        required_sources = {"efw_app.c", "efw_slots.c"}
        include_ok = "generated" in include_text and "efw/include" in include_text
        _check(
            checks, "stm32.keil_sources",
            required_sources <= sources and include_ok,
            f"生成源 {sorted(required_sources - sources) or '-'}；include {'ok' if include_ok else '缺失'}",
            "把 generated/efw_app.c、efw_slots.c 加入 Keil，并加入 generated 与 efw/include 搜索路径",
        )
    else:
        checks.append({
            "id": "stm32.keil_sources", "status": "skipped", "severity": "skipped",
            "message": "v1 工程跳过生成物接入检查", "hint": "先迁移到 v2",
        })
    return {
        "project_file": project_value,
        "target": selected["name"],
        "compiler": "keil_ac6" if selected["uac6"] else "keil_ac5",
        "uv4": str(keil["uv4"]) if keil["uv4"] else None,
        "armclang": str(keil["armclang"]) if keil["armclang"] else None,
        "packs": str(keil["packs"]) if keil["packs"] else None,
    }


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
    missing: list[str] = []
    changed: list[str] = []
    for name, digest in sorted(artifacts.items()):
        if not isinstance(name, str) or not isinstance(digest, str):
            continue
        path = root / name
        if not path.is_file():
            missing.append(name)
        elif _sha256_file(path) != digest:
            changed.append(name)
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
    backend = str(build.get("backend") or ("keil" if kind == "stm32" else "host_cmake"))
    version = model.get("version")
    checks: list[dict] = []
    _check(checks, "model.version", version == 2, "工程是 v2" if version == 2 else f"工程版本是 {version!r}，需要迁移")
    backend_ok = backend in ("keil", "host_cmake") and (backend == "keil") == (kind == "stm32")
    _check(checks, "build.backend", backend_ok, f"backend={backend}", "STM32 用 keil，Host 用 host_cmake")
    efw = efw_root()
    _check(checks, "efw.source", (efw / "include" / "efw" / "efw.h").is_file(), f"EFW_ROOT={efw}")
    cmake = shutil.which("cmake")
    keil_info: dict = {}
    if kind == "stm32":
        checks.append({"id": "toolchain.cmake", "status": "skipped", "severity": "skipped", "message": "STM32/Keil 工程不使用 CMake", "hint": ""})
        checks.append({"id": "toolchain.compiler", "status": "skipped", "severity": "skipped", "message": "STM32/Keil 工程由 Keil 构建", "hint": ""})
        keil_info = _keil_checks(root, model, build, platform, checks)
        checks.append({"id": "generated.entry", "status": "skipped", "severity": "skipped", "message": "STM32 不生成宿主入口", "hint": ""})
    else:
        _check(checks, "toolchain.cmake", cmake is not None, f"cmake={cmake or '未找到'}", "安装 cmake 3.16+")
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang") or shutil.which("cl")
        _check(
            checks,
            "toolchain.compiler",
            compiler is not None,
            f"compiler={compiler or '未找到'}",
            "安装 gcc/clang 或从 Visual Studio 开发者命令行启动",
            severity="warning",
        )
        entry = root / "generated"
        _check(
            checks,
            "generated.entry",
            (entry / "CMakeLists.txt").is_file() and (entry / "efw_app.c").is_file() and (entry / "efw_slots.c").is_file(),
            "generated/ 构建入口",
            "先在 Studio 执行“生成预览 → 提交生成”",
        )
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
            "kind": kind, "profile": platform.get("profile"), "backend": backend,
            **({"project_file": keil_info.get("project_file"), "target": keil_info.get("target"),
                "compiler": keil_info.get("compiler")} if keil_info else {}),
        },
        "tools": {
            "cmake": cmake, "efw_root": str(efw),
            **({"uv4": keil_info.get("uv4"), "armclang": keil_info.get("armclang"),
                "keil_packs": keil_info.get("packs")} if keil_info else {}),
        },
        "checks": checks,
        "diagnostics": diagnostics,
    }
