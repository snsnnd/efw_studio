"""Keil .uvprojx 最小集成：把 EFW 清单并入已有工程，不改其它节点。"""

from __future__ import annotations

import os
import posixpath
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from . import errors as E
from . import model
from .errors import StudioError

GROUP_NAME = "EFW"
DEFINE = "EFW_USER_CONFIG=<efw_user_config.h>"
MISC_FLAGS = ["-Wno-unsafe-buffer-usage", "-Wno-padded"]
BUILD_TIMEOUT = 600
_SKIP_DIRS = {"build", "build-target", "generated", "node_modules", ".git"}
_XML_DECL = re.compile(r"\s*<\?xml[^>]*\?>")
_XML_ENCODING = re.compile(r'encoding\s*=\s*"[^"]*"')


def find_project(root: Path) -> Path:
    """在工程内自动定位唯一的 .uvprojx。"""
    found = sorted(
        path
        for path in Path(root).rglob("*.uvprojx")
        if path.is_file() and not _SKIP_DIRS.intersection(path.parts)
    )
    if not found:
        raise StudioError(
            E.KEIL_PROJECT_MISSING,
            "工程内没有 .uvprojx",
            hint="用 --uvprojx 指定现有 Keil 工程路径",
        )
    if len(found) > 1:
        names = "、".join(path.name for path in found)
        raise StudioError(
            E.KEIL_PROJECT_MISSING,
            f"找到多个 .uvprojx：{names}",
            hint="用 --uvprojx 指定其中一个",
        )
    return found[0]


def apply(
    root: Path,
    uvprojx: Path,
    manifest: dict,
    target: str | None = None,
    write: bool = False,
) -> dict:
    """把清单并入 .uvprojx；write=False 时只返回计划。"""
    path = Path(uvprojx)
    if not path.is_file():
        raise StudioError(
            E.KEIL_PROJECT_MISSING,
            f"找不到 Keil 工程：{path}",
            hint="确认 --uvprojx 指向已有的 .uvprojx",
        )
    raw = path.read_bytes()
    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        document = ET.fromstring(raw, parser=parser)
    except (ET.ParseError, ValueError) as exc:
        raise StudioError(
            E.KEIL_PROJECT_INVALID,
            f"{path.name} 不是合法 XML：{exc}",
            hint="先用 Keil 打开并保存一次，确认工程文件可正常解析",
        )

    if document.tag != "Project":
        raise StudioError(E.KEIL_PROJECT_INVALID, f"{path.name} 的根节点不是 Project")
    targets = document.findall("./Targets/Target")
    if not targets:
        raise StudioError(E.KEIL_PROJECT_INVALID, f"{path.name} 中没有 Target")

    selected = [
        item
        for item in targets
        if target is None or (item.findtext("TargetName") or "").strip() == target
    ]
    if not selected:
        names = "、".join((item.findtext("TargetName") or "?").strip() for item in targets)
        raise StudioError(
            E.KEIL_TARGET_MISSING,
            f"{path.name} 中没有目标 {target!r}",
            hint=f"现有目标：{names}",
        )

    base = path.parent
    source_paths = [Path(root) / relative for relative in manifest["sources"]]
    include_paths = [Path(root) / relative for relative in manifest["include_dirs"]]
    platform_name = (manifest.get("platform_init") or "").strip()
    platform_files = _find_definition(selected, base, platform_name)

    reports = []
    changed = False
    for item in selected:
        name = (item.findtext("TargetName") or "?").strip()
        style = _path_style(item)
        sources = [(item_path, _keil_path(item_path, base, style)) for item_path in source_paths]
        includes = [_keil_path(item_path, base, style) for item_path in include_paths]
        report = _update_target(item, name, sources, includes)
        reports.append(report)
        changed = changed or any(report["added"].values())

    written = False
    if write and changed:
        _write_text_atomic(path, _dump(document, raw))
        written = True

    return {
        "uvprojx": _posix(path, Path(root)),
        "written": written,
        "targets": reports,
        "platform_init_check": {
            "name": platform_name,
            "defined": bool(platform_files),
            "files": platform_files,
        },
    }


def _update_target(target: ET.Element, name: str, sources, includes) -> dict:
    groups = target.find("Groups")
    if groups is None:
        raise StudioError(
            E.KEIL_UNSUPPORTED,
            f"目标 {name} 缺少 Groups 节点",
            hint="用 Keil 重新保存一次工程，或手动在工程中加入任意分组",
        )
    controls = target.find("./TargetOption/TargetArmAds/Cads/VariousControls")
    if controls is None:
        raise StudioError(
            E.KEIL_UNSUPPORTED,
            f"目标 {name} 缺少 Cads/VariousControls 节点",
            hint="该工程可能不是 ARM-ADS 工具链，v1 只支持 Keil MDK",
        )

    existing = {
        _norm(file.findtext("FilePath")) for file in target.iter("File")
    }
    existing.discard("")
    group = _ensure_group(groups)
    files = group.find("Files")
    added_sources = []
    for source, relative in sources:
        key = _norm(relative)
        if key in existing:
            continue
        existing.add(key)
        _add_file(files, source.name, relative)
        added_sources.append(relative)

    added_includes = _merge_list(
        controls, "IncludePath", includes, separator=";"
    )
    added_defines = _merge_list(controls, "Define", [DEFINE], separator=",")
    ac6 = (target.findtext("uAC6") or "").strip() == "1"
    added_misc = (
        _merge_list(controls, "MiscControls", MISC_FLAGS, separator=" ") if ac6 else []
    )
    return {
        "name": name,
        "added": {
            "sources": added_sources,
            "include_dirs": added_includes,
            "defines": added_defines,
            "misc_controls": added_misc,
        },
    }


def _ensure_group(groups: ET.Element) -> ET.Element:
    for group in groups.findall("Group"):
        if (group.findtext("GroupName") or "").strip() == GROUP_NAME:
            return group
    group = ET.SubElement(groups, "Group")
    ET.SubElement(group, "GroupName").text = GROUP_NAME
    ET.SubElement(group, "Files")
    return group


def _add_file(files: ET.Element, name: str, relative: str) -> None:
    node = ET.SubElement(files, "File")
    ET.SubElement(node, "FileName").text = name
    ET.SubElement(node, "FileType").text = _file_type(name)
    ET.SubElement(node, "FilePath").text = relative


def _file_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix in (".cpp", ".cxx", ".cc"):
        return "8"
    if suffix in (".s", ".asm"):
        return "2"
    return "1"


def _merge_list(controls: ET.Element, tag: str, values: list[str], separator: str) -> list[str]:
    node = controls.find(tag)
    if node is None:
        node = ET.Element(tag)
        if tag == "MiscControls":
            position = 0
        elif tag == "Define":
            include = controls.find("IncludePath")
            position = list(controls).index(include) if include is not None else len(controls)
        else:
            position = len(controls)
        controls.insert(position, node)
    current = [item.strip() for item in (node.text or "").split(separator) if item.strip()]
    seen = {_norm(item) for item in current}
    added = []
    for value in values:
        if _norm(value) in seen:
            continue
        seen.add(_norm(value))
        current.append(value)
        added.append(value)
    if current:
        node.text = separator.join(current)
    return added


def _keil_path(target: Path, base: Path, separator: str = "\\") -> str:
    relative = model.relative_posix(target, base)
    return relative.replace("/", separator)


def _path_style(target: ET.Element) -> str:
    """跟随工程既有文件路径的分隔符，避免同一工程出现两种写法。"""
    samples = [file.findtext("FilePath") or "" for file in target.iter("File")]
    controls = target.find("./TargetOption/TargetArmAds/Cads/VariousControls")
    if controls is not None:
        samples.append(controls.findtext("IncludePath") or "")
    if any("\\" in item for item in samples):
        return "\\"
    if any("/" in item for item in samples):
        return "/"
    return "\\"


def _norm(text) -> str:
    value = (text or "").strip().replace("\\", "/")
    if not value:
        return ""
    return posixpath.normpath(value).lower()


def _posix(target: Path, base: Path) -> str:
    return model.relative_posix(target, base)


def _dump(document: ET.Element, raw: bytes) -> str:
    """还原工程文本：统一按 UTF-8 写回，并同步修正 XML 声明里的编码。"""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StudioError(
            E.KEIL_PROJECT_INVALID,
            f"工程文件不是 UTF-8 编码：{exc}",
            hint="用 Keil 打开并另存一次（默认 UTF-8），再运行 --write",
        )
    declaration = _XML_DECL.match(text)
    prefix = '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>'
    if declaration:
        prefix = _XML_ENCODING.sub('encoding="UTF-8"', declaration.group(0).strip())
    ET.indent(document, space="\t")
    body = ET.tostring(document, encoding="unicode")
    output = f"{prefix}\n{body}\n"
    if "\r\n" in text:
        output = output.replace("\n", "\r\n")
    return output


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".efw.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _find_definition(targets: list[ET.Element], base: Path, name: str) -> list[str]:
    """在工程已包含的 .c 文件中查找函数定义。"""
    if not name:
        return []
    pattern = re.compile(
        r"(?m)^[ \t]*(?!\s*(?:return|if|while|for|switch)\b)[^;{}\n]*\b"
        + re.escape(name)
        + r"\s*\([^;{}]*\)\s*(?:\r?\n[ \t]*)?\{"
    )
    found = []
    for target in targets:
        for node in target.iter("File"):
            value = (node.findtext("FilePath") or "").strip()
            if not value.lower().endswith(".c"):
                continue
            path = Path(value.replace("\\", "/"))
            if not path.is_absolute():
                path = base / path
            if not path.is_file():
                continue
            if pattern.search(path.read_text(encoding="utf-8", errors="replace")):
                found.append(_posix(path, base))
    return sorted(set(found))


def parse_build_log(text: str) -> tuple[int | None, int | None]:
    """从 UV4 日志末尾读取 Error/Warning 计数。"""
    matches = re.findall(r"(\d+)\s+Error\(s\),\s*(\d+)\s+Warning\(s\)", text)
    if not matches:
        return None, None
    errors, warnings = matches[-1]
    return int(errors), int(warnings)


def find_uv4(explicit: str | None = None) -> Path:
    """定位 UV4.exe：参数 > EFW_UV4/UV4 环境变量 > PATH > 常见安装目录。"""
    for label, value in (
        ("--uv4", explicit),
        ("EFW_UV4", os.environ.get("EFW_UV4")),
        ("UV4", os.environ.get("UV4")),
    ):
        if not value:
            continue
        candidate = Path(value)
        if candidate.is_file():
            return candidate
        raise StudioError(
            E.KEIL_UNSUPPORTED,
            f"{label} 指向的 UV4 不存在：{value}",
            hint="检查路径，或改用 --uv4 指定",
            exit_code=E.EXIT_ENV,
        )

    found = shutil.which("UV4") or shutil.which("UV4.exe")
    if found:
        return Path(found)

    for root in (os.environ.get("KEIL_ROOT"), r"C:\Keil_v5"):
        if root:
            candidate = Path(root) / "UV4" / "UV4.exe"
            if candidate.is_file():
                return candidate

    raise StudioError(
        E.KEIL_UNSUPPORTED,
        "找不到 UV4.exe",
        hint="用 --uv4 指定，或把 UV4 加入 PATH，或设置 EFW_UV4",
        exit_code=E.EXIT_ENV,
    )


def build(
    root: Path,
    uvprojx: Path,
    uv4: str | None = None,
    target: str | None = None,
    timeout: int = BUILD_TIMEOUT,
) -> dict:
    """调用 UV4 批量构建，并解析日志中的错误/警告数。"""
    tool = find_uv4(uv4)
    log_path = uvprojx.parent / f"{uvprojx.stem}-efw-build.log"
    command = [str(tool), "-b", str(uvprojx)]
    if target:
        command.extend(["-t", target])
    command.extend(["-j0", "-o", str(log_path)])

    try:
        process = subprocess.run(
            command,
            cwd=str(uvprojx.parent),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise StudioError(
            E.BUILD_FAILED,
            f"UV4 构建超过 {timeout}s 未完成",
            hint=f"查看日志 {log_path}",
            exit_code=E.EXIT_FAIL,
        ) from exc

    if log_path.is_file():
        text = log_path.read_text(encoding="utf-8", errors="replace")
    else:
        text = (process.stdout or "") + (process.stderr or "")
    errors, warnings = parse_build_log(text)
    ok = process.returncode in (0, 1) and errors in (0, None)
    return {
        "ok": ok,
        "exit": process.returncode,
        "errors": errors,
        "warnings": warnings,
        "log": _posix(log_path, root),
        "uv4": str(tool),
    }
