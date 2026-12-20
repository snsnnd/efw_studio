"""STM32 external-project inspection for the target-platform system.

This module only inspects CubeMX/Keil-owned files and local tools.  It does not
invoke Keil, rewrite a .ioc file, or generate hardware initialization code.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _local_path(value: str, base: Path | None = None) -> Path:
    """把 Windows 路径转成当前 WSL 可检查的路径；原生 Windows 保持原样。"""
    text = value.strip()
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", text)
    if match and os.name != "nt":
        relative = match.group(2).replace("\\", "/")
        return Path(f"/mnt/{match.group(1).lower()}/{relative}")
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
            [str(executable), "--version"], stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=10, check=False, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (result.stdout or "") + (result.stderr or "")
    match = re.search(r"Arm Compiler for Embedded\s+([0-9.]+)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line[:80] or None


def discover_keil() -> dict[str, Any]:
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


def inspect_uvprojx(path: Path) -> dict[str, Any]:
    """Read-only parse of Keil targets, compiler settings and source files."""
    tree = ET.parse(path)
    root = tree.getroot()
    targets: list[dict[str, Any]] = []
    for target in root.findall(".//Targets/Target"):
        include_text = ";".join(
            item.text.strip() for item in target.findall(".//IncludePath")
            if item.text and item.text.strip()
        )
        targets.append({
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
        })
    return {"path": str(path), "targets": targets}


def keil_checks(
    root: Path,
    model: dict[str, Any],
    build: dict[str, Any],
    platform: dict[str, Any],
    checks: list[dict[str, Any]],
    check: Callable[..., None],
) -> dict[str, Any]:
    """Run STM32 external-project checks through the generic check collector."""
    project_value = build.get("project_file") or platform.get("keil_project")
    project_path = _local_path(str(project_value), root) if project_value else None
    project_ok = bool(project_path and project_path.is_file())
    check(checks, "stm32.keil_project", project_ok, f"Keil 工程 {project_value or '-'}", "由 CubeMX/Keil 生成 .uvprojx")
    ioc = platform.get("ioc")
    check(checks, "stm32.ioc", isinstance(ioc, str) and (root / ioc).is_file(), f"CubeMX 工程 {ioc or '-'}")
    if not project_ok or project_path is None:
        return {"project_file": project_value, "target": None, "compiler": None}
    try:
        inspected = inspect_uvprojx(project_path)
    except (OSError, ET.ParseError) as error:
        check(checks, "stm32.keil_target", False, f"uvprojx 无法解析：{error}", "重新生成 Keil 工程")
        return {"project_file": project_value, "target": None, "compiler": None}
    targets = inspected["targets"]
    configuration = build.get("configuration")
    selected = next((item for item in targets if configuration and item["name"] == configuration), None)
    if selected is None and configuration is None and len(targets) == 1:
        selected = targets[0]
    check(
        checks, "stm32.keil_target", selected is not None,
        f"Target {selected['name'] if selected else (configuration or '未选择')}",
        "在 efw.json build.configuration 指定真实 Target",
    )
    if selected is None:
        return {"project_file": project_value, "target": None, "compiler": None}

    keil = discover_keil()
    check(checks, "stm32.keil_uv4", keil["uv4"] is not None, f"UV4 {keil['uv4'] or '未找到'}", "安装 Keil MDK 或设置 EFW_UV4")
    explicit_compiler = str(build.get("compiler_id") or "")
    compiler_ok = bool(selected["uac6"] and keil["armclang"] is not None)
    check(
        checks, "stm32.keil_compiler", compiler_ok,
        f"ARMCLANG {keil['armclang_version'] or keil['armclang'] or '未找到'}；uAC6={selected['uac6']}",
        "使用 Arm Compiler 6（uAC6=1）并安装 armclang；不要依赖 pCCUsed",
    )
    if explicit_compiler and selected["uac6"] and explicit_compiler != "keil_ac6":
        check(checks, "stm32.keil_compiler_id", False, f"build.compiler_id={explicit_compiler}", "STM32 AC6 工程应为 keil_ac6")
    pack_id = selected["pack_id"]
    pack_found = False
    if keil["packs"] is not None and pack_id:
        parts = pack_id.split(".")
        if len(parts) >= 3:
            vendor, name, version = parts[0], parts[1], ".".join(parts[2:])
            pack_found = (keil["packs"] / vendor / name / version).is_dir()
    if pack_id:
        check(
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
        check(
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


__all__ = ["discover_keil", "inspect_uvprojx", "keil_checks"]
