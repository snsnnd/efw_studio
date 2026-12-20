"""项目业务：项目 CRUD、文件读写、revision、模板检查与源码索引。"""
from __future__ import annotations

import json
import os
import re
import threading
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

from .fsutil import (
    ServiceError,
    atomic_write,
    canonical_hash,
    digest,
    json_text,
    load_json,
    revision_of,
    safe_path,
)

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
MARKER = re.compile(r"^[ \t]*/\* EFW USER (BEGIN|END) ([a-z][a-z0-9_]{0,63}) \*/\r?$", re.M)

# ---- C 函数签名扫描（正则级启发式，不是完整 C 解析器）----

_CALL_KEYWORDS = {"if", "for", "while", "switch", "sizeof", "return", "else", "goto", "do", "case"}
_TYPE_WORDS = {"void", "char", "short", "int", "long", "float", "double", "signed", "unsigned",
               "const", "volatile", "struct", "union", "enum"}
_STORAGE = {"static", "extern", "inline", "register"}
_SIG_RE = re.compile(r"([A-Za-z_]\w*)\s*\(")


def _code_without_noise(text: str) -> str:
    """剔除注释与预处理行，但保持换行结构不变（行号与原文件一致）。"""
    text = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r"^[ \t]*#[^\n]*", "", text, flags=re.M)
    return text


def _norm_ws(text: str) -> str:
    return re.sub(r"\s*\*\s*", "*", re.sub(r"\s+", " ", text.strip()))


def _has_type_word(text: str) -> bool:
    return any(tok in _TYPE_WORDS or tok.endswith("_t") for tok in text.replace("*", " * ").split())


def _norm_param(raw: str) -> str | None:
    """参数类型归一：去参数名、空白与 * 归一。无法识别返回 None（整条跳过）。"""
    t = raw.strip()
    if not t:
        return None
    m = re.search(r"\s*[A-Za-z_]\w*$", t)
    if m and t[: m.start()].strip():
        prefix = t[: m.start()].strip()
        if "*" in prefix or _has_type_word(prefix) or prefix.endswith(("]", ">")):
            t = prefix
    return _norm_ws(t)


def _port_value_type(c_type: str) -> str:
    """把常见 C 标量归一为 PortContract v1 类型；复杂类型保留为 struct: 标识。"""
    normalized = _norm_ws(c_type).removeprefix("const ").removeprefix("volatile ")
    aliases = {
        "bool": "bool", "_Bool": "bool", "char": "i8", "signed char": "i8", "int8_t": "i8",
        "unsigned char": "u8", "uint8_t": "u8", "short": "i16", "short int": "i16", "int16_t": "i16",
        "unsigned short": "u16", "unsigned short int": "u16", "uint16_t": "u16", "int": "i32",
        "signed int": "i32", "int32_t": "i32", "unsigned int": "u32", "uint32_t": "u32",
        "float": "f32", "void": "void",
    }
    if normalized in aliases:
        return aliases[normalized]
    if normalized.startswith("struct ") and "*" not in normalized and normalized[7:].strip():
        return f"struct:{normalized[7:].strip()}"
    return "unknown"


def _param_spec(raw: str, index: int) -> dict[str, str] | None:
    """保留参数名与归一化类型，供语义卡片绑定函数后刷新输入槽位。"""
    param_type = _norm_param(raw)
    if param_type is None:
        return None
    name = f"arg{index}"
    match = re.search(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$", raw.strip())
    if match and match.start() > 0 and _has_type_word(raw[: match.start()].strip()):
        name = match.group(1)
    return {"name": name, "type": param_type, "value_type": _port_value_type(param_type)}


def _norm_return(head: str) -> str:
    return _norm_ws(" ".join(t for t in head.split() if t not in _STORAGE))


def _iter_signatures(text: str):
    """产出 {name, ret, params, kind, line}。变量/宏调用/函数指针靠头部形态自然过滤。"""
    for m in _SIG_RE.finditer(text):
        name = m.group(1)
        if name in _CALL_KEYWORDS:
            continue
        seg = max(text.rfind(";", 0, m.start()), text.rfind("{", 0, m.start()), text.rfind("}", 0, m.start()))
        head = (text[seg + 1: m.start()] if seg >= 0 else text[: m.start()]).strip()
        if not head or "=" in head or "(" in head or head.endswith((".", "->")) or head.split()[0] in _CALL_KEYWORDS:
            continue
        depth, j = 1, m.end()
        while j < len(text) and depth:
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
            j += 1
        if depth:
            continue
        k = j
        while k < len(text) and text[k] in " \t\r\n":
            k += 1
        if k >= len(text) or text[k] not in ";{":
            continue
        p = text[m.end(): j - 1].strip()
        if p in ("", "void"):
            params: list[str] = []
            param_specs: list[dict[str, str]] = []
        else:
            parts, buf, inner = [], "", 0
            for ch in p:
                if ch == "(":
                    inner += 1
                elif ch == ")":
                    inner -= 1
                if ch == "," and inner == 0:
                    parts.append(buf)
                    buf = ""
                else:
                    buf += ch
            parts.append(buf)
            params = []
            param_specs = []
            broken = False
            for index, part in enumerate(parts):
                np = _norm_param(part)
                spec = _param_spec(part, index)
                if np is None or spec is None:
                    broken = True
                    break
                params.append(np)
                param_specs.append(spec)
            if broken:
                continue
        ret = _norm_return(head)
        if not ret:
            continue
        yield {"name": name, "ret": ret, "value_type": _port_value_type(ret), "params": params, "param_specs": param_specs,
               "kind": "decl" if text[k] == ";" else "def",
               "line": text.count("\n", 0, m.start()) + 1}


def _preprocessor_branch_path(source: str, line_number: int) -> tuple[int, ...]:
    """Return the active #if/#else branch path for a source line."""
    branches: list[int] = []
    for number, line in enumerate(source.splitlines(), 1):
        if number > line_number:
            break
        directive = re.match(r"^[ \t]*#\s*(if|ifdef|ifndef|elif|else|endif)\b", line)
        if not directive:
            continue
        kind = directive.group(1)
        if kind in {"if", "ifdef", "ifndef"}:
            branches.append(0)
        elif kind in {"elif", "else"} and branches:
            branches[-1] += 1
        elif kind == "endif" and branches:
            branches.pop()
    return tuple(branches)


def project_root(path: str) -> Path:
    root = Path(path).expanduser().resolve()
    if root.is_file() and root.name == "efw.json":
        root = root.parent
    return root


def _user_path(path: str) -> Path:
    """Normalize Windows paths received by a service running under WSL/Linux."""
    if isinstance(path, str) and os.name != "nt" and re.match(r"^[A-Za-z]:[\\/]", path):
        drive = path[0].lower()
        tail = path[2:].replace("\\", "/").lstrip("/")
        return Path("/mnt") / drive / tail
    return Path(path)


def _platform(model: object) -> dict:
    value = model.get("platform") if isinstance(model, dict) else None
    return value if isinstance(value, dict) else {}


def _configured_roots(root: Path, model: object, scan: bool = False) -> list[str]:
    platform = _platform(model)
    key = "scan_roots" if scan else "source_roots"
    raw = platform.get(key) if platform else None
    candidates = raw if isinstance(raw, list) else ["src", "board"]
    roots: list[str] = []
    for item in candidates:
        if not isinstance(item, str) or not item or "\\" in item:
            continue
        parts = PurePosixPath(item).parts
        if not parts or any(part in ("", ".", "..") for part in parts):
            continue
        if (root / item).is_dir() and item not in roots:
            roots.append(item)
    return roots


def list_files(root: Path, model: object | None = None, scan: bool = False) -> list[str]:
    """配置源码根目录下递归的 .c/.h 相对路径（排序，排除点开头与符号链接）。"""
    names: list[str] = []
    for folder in _configured_roots(root, model, scan=scan):
        for entry in _walk_project_tree(root / folder):
            if entry.is_dir:
                continue
            if entry.name.startswith(".") or Path(entry.name).suffix not in {".c", ".h"}:
                continue
            names.append(Path(entry.path).relative_to(root).as_posix())
    return sorted(names)


def list_directories(root: Path, model: object | None = None) -> list[str]:
    """配置源码根目录下的源码目录，包含空目录供文件树展示。"""
    names: list[str] = []
    for folder in _configured_roots(root, model):
        names.append(folder)
        for entry in _walk_project_tree(root / folder):
            if entry.is_dir and not entry.name.startswith("."):
                names.append(Path(entry.path).relative_to(root).as_posix())
    return sorted(names)


class _ProjectTreeEntry:
    def __init__(self, path: str, name: str, is_dir: bool):
        self.path = path
        self.name = name
        self.is_dir = is_dir


def _walk_project_tree(base: Path):
    stack = [str(base)]
    while stack:
        directory = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            if is_dir:
                stack.append(entry.path)
            elif not entry.is_file(follow_symlinks=False):
                continue
            yield _ProjectTreeEntry(entry.path, entry.name, is_dir)


def _relative_project_path(root: Path, base: Path, raw: str) -> str | None:
    """把 CubeMX/Keil 的 Windows 相对路径安全地归一为项目内 POSIX 路径。"""
    value = raw.strip().replace("\\", "/")
    if not value or value.startswith("$") or ":" in value:
        return None
    candidate = (base / PurePosixPath(value)).resolve()
    try:
        return candidate.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def _parse_ioc(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return values
    for line in lines:
        if "=" not in line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _keil_project_info(root: Path, path: Path | None) -> dict[str, object]:
    """读取 Keil 工程的目标、源码清单和头文件搜索路径。"""
    if path is None or not path.is_file():
        return {"files": [], "include_roots": [], "target": ""}
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError):
        return {"files": [], "include_roots": [], "target": ""}

    def text(tag: str) -> str:
        for item in tree.iter():
            if item.tag.rsplit("}", 1)[-1] == tag and item.text:
                return item.text.strip()
        return ""

    files: list[str] = []
    for item in tree.iter():
        if item.tag.rsplit("}", 1)[-1] != "FilePath" or not item.text:
            continue
        rel = _relative_project_path(root, path.parent, item.text)
        if rel and rel.endswith((".c", ".h")) and (root / rel).is_file() and rel not in files:
            files.append(rel)

    include_roots: list[str] = []
    for item in tree.iter():
        if item.tag.rsplit("}", 1)[-1] != "IncludePath" or not item.text:
            continue
        for raw in item.text.split(";"):
            rel = _relative_project_path(root, path.parent, raw)
            if rel and (root / rel).is_dir() and rel not in include_roots:
                include_roots.append(rel)
    return {"files": sorted(files), "include_roots": sorted(include_roots), "target": text("TargetName") or text("Device")}


def _find_stm32_project(path: str) -> tuple[Path, Path | None, Path | None]:
    candidate = Path(path).expanduser().resolve()
    if candidate.is_file():
        if candidate.suffix.lower() == ".ioc":
            return candidate.parent, candidate, None
        if candidate.suffix.lower() == ".uvprojx":
            root = candidate.parent.parent if candidate.parent.name.lower() in {"mdk-arm", "mdk"} else candidate.parent
            ioc = next(iter(sorted(root.glob("*.ioc"))), None)
            return root, ioc, candidate
        raise ServiceError("BAD_PATH", "导入路径必须是工程目录、.ioc 或 .uvprojx 文件")
    if not candidate.is_dir():
        raise ServiceError("NOT_FOUND", f"导入路径不存在：{path}")
    root = candidate.parent if candidate.name.lower() in {"mdk-arm", "mdk"} and (candidate.parent / "Core").is_dir() else candidate
    ioc = next(iter(sorted(root.glob("*.ioc"))), None)
    uvprojx = next(iter(sorted(root.glob("MDK-ARM/*.uvprojx"))), None)
    if uvprojx is None:
        uvprojx = next(iter(sorted(root.glob("*.uvprojx"))), None)
    if ioc is None and uvprojx is None:
        raise ServiceError("NOT_FOUND", "未找到 .ioc 或 .uvprojx：请选择 STM32CubeMX/Keil 工程根目录")
    return root, ioc, uvprojx


def _import_name(root: Path, ioc_values: dict[str, str], keil: dict[str, object]) -> str:
    raw = ioc_values.get("ProjectManager.ProjectName") or str(keil.get("target") or root.name)
    name = re.sub(r"[^a-zA-Z0-9_]", "_", raw).lower().strip("_")
    if not name or not name[0].isalpha():
        name = f"stm32_{name}" if name else "stm32_project"
    return name[:24]


def _is_g431_device(*values: object) -> bool:
    text = " ".join(str(value or "") for value in values).lower()
    return "stm32g431" in re.sub(r"[^a-z0-9]", "", text)


def _stm32_import_model(root: Path, ioc: Path | None, uvprojx: Path | None) -> dict:
    ioc_values = _parse_ioc(ioc) if ioc else {}
    keil = _keil_project_info(root, uvprojx)
    project_files = [item for item in keil.get("files", []) if isinstance(item, str)]
    visible_roots = sorted({PurePosixPath(item).parts[0] for item in project_files if PurePosixPath(item).parts})
    if not visible_roots:
        visible_roots = [name for name in ("Core", "Drivers", "bsp") if (root / name).is_dir()]
    vendor_roots = {"drivers", "middlewares", "rte", "mdk-arm", "mdk"}
    scan_roots = [name for name in visible_roots if name.lower() not in vendor_roots]
    if not scan_roots:
        scan_roots = [name for name in visible_roots if (root / name).is_dir()]
    device = ioc_values.get("Mcu.Name") or ioc_values.get("ProjectManager.DeviceId") or str(keil.get("target") or "")
    is_g431 = _is_g431_device(device, keil.get("target")) and (root / "Makefile").is_file()
    platform = {
        "kind": "stm32",
        "generator": "STM32CubeMX" if ioc else "Keil",
        "ioc": ioc.relative_to(root).as_posix() if ioc else None,
        "keil_project": uvprojx.relative_to(root).as_posix() if uvprojx else None,
        "device": device,
        "cube_version": ioc_values.get("MxCube.Version", ""),
        "toolchain": ioc_values.get("ProjectManager.TargetToolchain", "") or ("Keil" if uvprojx else ""),
        "source_roots": visible_roots,
        "scan_roots": scan_roots,
        "include_roots": keil.get("include_roots", []),
        "project_dir": ".",
        "external_project": True,
        "profile": "stm32g431rbtx" if is_g431 else "stm32_default",
    }
    model: dict[str, object] = {
        "version": 2,
        "name": _import_name(root, ioc_values, keil),
        "tick_ms": 1,
        "platform": platform,
        "components": [],
        "links": [],
    }
    if is_g431:
        model["build"] = {
            "backend": "g431_gnu_make",
            "compiler_id": "arm_gnu",
            "configuration": "default",
            "project_file": "Makefile",
        }
    return model


def import_stm32_project(path: str) -> dict:
    """原地导入 CubeMX/Keil 工程，仅新增 efw.json，不复制或改写原工程文件。"""
    root, ioc, uvprojx = _find_stm32_project(path)
    manifest = root / "efw.json"
    if manifest.exists():
        raise ServiceError("CONFLICT", "该目录已有 efw.json，请直接打开现有 EFW 项目")
    model = _stm32_import_model(root, ioc, uvprojx)
    atomic_write(manifest, json_text(model))
    return open_project(str(root))


def list_generated(root: Path) -> list[str]:
    """generated/ 下工具生成的文件（工具所有，UI 只读展示）。"""
    base = root / "generated"
    if not base.is_dir() or base.is_symlink():
        return []
    out = []
    for item in base.rglob("*"):
        if item.is_symlink() or not item.is_file():
            continue
        rel = item.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        out.append(rel.as_posix())
    return sorted(out)


def open_project(path: str) -> dict:
    root = project_root(path)
    manifest = root / "efw.json"
    if not manifest.is_file():
        raise ServiceError("NOT_FOUND", "未找到 efw.json：请选择包含 efw.json 的项目目录")
    model = load_json(manifest)
    if not isinstance(model, dict):
        raise ServiceError("BAD_MODEL", "efw.json 顶层必须是对象，请修复后重新打开")
    name = model.get("name")
    version = model.get("version")
    if version != 2 or isinstance(version, bool):
        raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
    from .studio.layout import read_layout

    layout_read = read_layout(root, model)
    layout_view = {
        "layout": layout_read.data,
        "layout_revision": layout_read.revision,
        "layout_error": layout_read.error,
        "layout_warnings": list(layout_read.warnings),
    }
    index = _index_snapshot(root, model)
    decls, defs = index["decls"], index["defs"]
    tree = _cached_project_tree(root, model)
    files, directories = tree if tree is not None else (list_files(root, model), list_directories(root, model))
    return {
        "path": str(root),
        "name": name if isinstance(name, str) else root.name,
        "model": model,
        **layout_view,
        "capabilities": {"blueprint_save": True, "layout": True},
        "revision": revision_of(manifest.read_bytes()),
        "files": files,
        "directories": directories,
        "generated": list_generated(root),
        # 源码函数记录：只暴露实际定义，供语义卡片绑定
        "functions": _function_cards(decls, defs, root),
        # C 类型元数据只用于属性/消息 schema 预览，不自动改变组件语义
        "types": index["types"],
        "index": {
            "fresh": index["fresh"],
            "pending": index["pending"],
            "removed": index["removed"],
        },
        **({"platform": model["platform"]} if isinstance(model.get("platform"), dict) else {}),
    }


def create_project(path: str, name: str) -> dict:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ServiceError("BAD_NAME", "项目名称须以小写字母开头，只含小写字母、数字、下划线，最长 24 个字符")
    root = Path(path).expanduser().resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ServiceError("NOT_EMPTY", "请选择一个不存在或为空的目录来创建项目")
    root.mkdir(parents=True, exist_ok=True)
    atomic_write(
        root / "efw.json",
        json_text({
            "version": 2,
            "name": name,
            "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "components": [],
            "links": [],
        }),
    )
    (root / "src").mkdir()
    (root / "board").mkdir()
    return open_project(str(root))


def ensure_directory(path: str, name: str) -> dict:
    """创建项目源码目录，供 module 卡片建立自己的 src/<module_id>/ 作用域。"""
    root = project_root(path)
    if not (root / "efw.json").is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    if not isinstance(name, str) or not name.startswith(("src/", "board/")) or name.endswith("/"):
        raise ServiceError("BAD_NAME", f"源码目录必须位于 src/ 或 board/ 下：{name}")
    parts = PurePosixPath(name).parts
    if len(parts) < 2 or any(not re.match(r"^[A-Za-z0-9_-]+$", part) for part in parts[1:]):
        raise ServiceError("BAD_NAME", f"源码目录名称不合法：{name}")
    target = safe_path(root, name)
    if target.exists() and not target.is_dir():
        raise ServiceError("BAD_NAME", f"源码目录路径已被文件占用：{name}")
    target.mkdir(parents=True, exist_ok=True)
    model = load_json(root / "efw.json")
    directories = list_directories(root, model)
    _refresh_index_tree_cache(root, model)
    return {"name": name, "directories": directories}


def _check_name(name: str, root: Path | None = None, model: object | None = None, for_write: bool = False) -> None:
    """读：efw.json、generated/ 任意文件、src|board 下 .c/.h；写：generated/ 拒绝（归工具）。"""
    if not isinstance(name, str) or not name:
        raise ServiceError("BAD_NAME", "文件名不能为空")
    if name == "efw.json":
        return
    if name == "layout.json":
        return
    if name.startswith("generated/"):
        if for_write:
            raise ServiceError("BAD_NAME", f"{name} 在 generated/ 下，归工具管理，请通过“生成”命令更新")
        return
    parts = PurePosixPath(name).parts
    roots = _configured_roots(root, model) if root is not None else ["src", "board"]
    if not parts or not any(name == folder or name.startswith(f"{folder}/") for folder in roots):
        joined = "、".join(f"{folder}/" for folder in roots)
        raise ServiceError("BAD_NAME", f"只能编辑这些源码目录下的文件：{joined}（当前：{name}）")
    if not name.endswith((".c", ".h")):
        raise ServiceError("BAD_NAME", f"只能编辑 .c/.h 源文件：{name}")


def _check_template(name: str, content: str) -> None:
    """后端最小检查：BEGIN/END 必须成对。完整锁定由前端 SourceEditor 负责。"""
    if not name.endswith((".c", ".h")):
        return
    matches = list(MARKER.finditer(content))
    if not matches:
        if "EFW USER" in content:
            raise ServiceError("TEMPLATE", f"{name}：模板标记不完整，请补齐 EFW USER BEGIN/END 标记再保存")
        return
    if len(matches) % 2:
        raise ServiceError("TEMPLATE", f"{name}：用户逻辑区的 BEGIN/END 必须成对")
    names: set[str] = set()
    for begin, end in zip(matches[::2], matches[1::2]):
        start = begin.end() + 1
        newline = 2 if content[: end.start()].endswith("\r\n") else 1
        finish = end.start() - newline
        if begin[1] != "BEGIN" or end[1] != "END" or end[2] != begin[2] or begin[2] in names or finish < start:
            raise ServiceError("TEMPLATE", f"{name}：模板逻辑区不得嵌套、重名或缺少边界换行")
        names.add(begin[2])


def search(path: str, query: str, regex: bool = False, case_sensitive: bool = False) -> dict:
    """全项目文本搜索：efw.json + src/、board/ 下所有源码，逐行匹配。"""
    if not isinstance(query, str) or not query.strip():
        raise ServiceError("BAD_PARAMS", "搜索内容不能为空")
    root = project_root(path)
    if not (root / "efw.json").is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    try:
        pattern = re.compile(query if regex else re.escape(query), 0 if case_sensitive else re.IGNORECASE)
    except re.error as exc:
        raise ServiceError("BAD_PARAMS", f"正则表达式不合法：{exc}") from exc
    files_out: list[dict] = []
    total = 0
    truncated = False
    model = load_json(root / "efw.json")
    for rel in ["efw.json", *list_files(root, model)]:
        target = root / rel
        if not target.is_file():
            continue
        matches: list[dict] = []
        for i, line in enumerate(target.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            m = pattern.search(line)
            if not m:
                continue
            text, col = _clip_line(line, m.start() + 1)
            matches.append({"line": i, "col": col, "len": m.end() - m.start(), "text": text})
            if len(matches) >= _MAX_MATCH_PER_FILE:
                break
        if matches:
            files_out.append({"name": rel, "matches": matches})
            total += len(matches)
        if total >= _MAX_TOTAL:
            truncated = True
            break
    return {"files": files_out, "total": total, "truncated": truncated}


_MAX_MATCH_PER_FILE = 50
_MAX_TOTAL = 500


def _clip_line(line: str, col: int) -> tuple[str, int]:
    """长行截断，保持匹配列可见。返回 (text, col)——col 相对返回文本。"""
    if len(line) <= 160:
        return line, col
    start = max(0, min(col - 60, len(line) - 140))
    prefix = "…" if start > 0 else ""
    end = start + 158
    text = prefix + line[start:end] + ("…" if end < len(line) else "")
    return text, col - start + len(prefix)


def read_file(path: str, name: str) -> dict:
    root = project_root(path)
    model = load_json(root / "efw.json") if (root / "efw.json").is_file() else {}
    _check_name(name, root, model)
    target = safe_path(root, name)
    if not target.is_file():
        raise ServiceError("NOT_FOUND", f"文件不存在：{name}")
    raw = target.read_bytes()
    return {"name": name, "content": raw.decode("utf-8", errors="replace"), "revision": revision_of(raw)}


def write_file(path: str, name: str, content: str, rev: str) -> dict:
    """保存三态：新文件（rev='' 且不存在）→ 创建；rev 匹配 → 原子覆盖；其余 → CONFLICT。绝不静默覆盖。"""
    root = project_root(path)
    model = load_json(root / "efw.json") if (root / "efw.json").is_file() else {}
    _check_name(name, root, model, for_write=True)
    target = safe_path(root, name)
    if not isinstance(content, str):
        raise ServiceError("BAD_PARAMS", "content 必须是字符串")
    if name in ("efw.json", "layout.json"):
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise ServiceError("BAD_MODEL", f"{name} 不是合法 JSON，已拒绝保存（第 {exc.lineno} 行第 {exc.colno} 列）") from exc
    _check_template(name, content)
    if target.is_file():
        current_rev = revision_of(target.read_bytes())
        if rev != current_rev:
            raise ServiceError("CONFLICT", f"{name} 已被外部修改。先复制需要保留的修改，再载入磁盘版本。")
    elif rev != "":
        raise ServiceError("CONFLICT", f"{name} 已被外部删除。请重新载入项目后再保存。")
    atomic_write(target, content)
    return read_file(path, name)


# ---- 源码索引缓存 ----

_INDEX_SCHEMA = 1
_INDEX_PARSER_VERSION = "c-symbols-v1"
_INDEX_LOCKS: dict[str, threading.RLock] = {}
_INDEX_LOCKS_GUARD = threading.Lock()


def _index_lock(root: Path) -> threading.RLock:
    key = str(root.resolve())
    with _INDEX_LOCKS_GUARD:
        return _INDEX_LOCKS.setdefault(key, threading.RLock())


def _parse_source_records(rel: str, text: str, known_records: list[dict]) -> dict[str, list[dict]]:
    """Parse one source file into a cacheable, self-contained record."""
    from .c_parser import _efw_annotations, scan_source

    parsed = scan_source(text, known_records)
    if parsed is None:
        signatures = list(_iter_signatures(_code_without_noise(text)))
        annotations = _efw_annotations(text, signatures)
        for signature in signatures:
            metadata = annotations.get(str(signature["name"]))
            if metadata:
                signature["efw"] = metadata
        parsed = {
            "decls": [item for item in signatures if item["kind"] == "decl"],
            "defs": [item for item in signatures if item["kind"] == "def"],
            "types": [],
        }
    scope = PurePosixPath(rel).parent.as_posix()
    scope = "" if scope == "." else scope
    for sig in [*parsed["decls"], *parsed["defs"]]:
        sig["file"] = rel
        sig["scope"] = scope
        sig["preprocessor_branch"] = _preprocessor_branch_path(text, int(sig.get("line", 1)))
    types: list[dict] = []
    for record in parsed.get("types", []):
        item = dict(record)
        item["file"] = rel
        item["scope"] = scope
        types.append(item)
    return {"decls": parsed["decls"], "defs": parsed["defs"], "types": types}


def _index_config_hash(model: object) -> str:
    platform = _platform(model)
    return canonical_hash({
        "parser": _INDEX_PARSER_VERSION,
        "scan_roots": platform.get("scan_roots", []),
        "include_roots": platform.get("include_roots", []),
    })


def _index_paths(root: Path) -> tuple[Path, Path]:
    index_root = root / ".efw" / "index"
    return index_root / "manifest.json", index_root / "files"


def _aggregate_index(file_records: dict[str, dict], pending: list[str], removed: list[str], fresh: bool, cache: bool) -> dict:
    decls: dict[str, list[dict]] = {}
    defs: dict[str, list[dict]] = {}
    types: list[dict] = []
    for rel in sorted(file_records):
        record = file_records[rel]
        for sig in record.get("decls", []):
            decls.setdefault(str(sig["name"]), []).append(sig)
        for sig in record.get("defs", []):
            defs.setdefault(str(sig["name"]), []).append(sig)
        types.extend(record.get("types", []))
    return {
        "decls": decls,
        "defs": defs,
        "types": sorted(types, key=lambda item: (str(item.get("name", "")), str(item.get("file", "")), int(item.get("line", 1)))),
        "files": file_records,
        "pending": sorted(pending),
        "removed": sorted(removed),
        "fresh": fresh,
        "cache": cache,
    }


def _read_index_state(root: Path, model: object) -> dict:
    manifest_path, files_root = _index_paths(root)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        manifest = None
    config_hash = _index_config_hash(model)
    cache_valid = isinstance(manifest, dict) and manifest.get("schema") == _INDEX_SCHEMA and manifest.get("config_hash") == config_hash
    entries = manifest.get("files", {}) if cache_valid and isinstance(manifest.get("files"), dict) else {}
    current = set(list_files(root, model, scan=True))
    file_records: dict[str, dict] = {}
    pending: list[str] = []
    for rel in sorted(current):
        target = root / rel
        entry = entries.get(rel) if isinstance(entries.get(rel), dict) else {}
        try:
            stat = target.stat()
        except OSError:
            pending.append(rel)
            continue
        shard_name = entry.get("shard")
        unchanged = (
            cache_valid
            and isinstance(entry.get("size"), int)
            and entry.get("size") == stat.st_size
            and isinstance(entry.get("mtime_ns"), int)
            and entry.get("mtime_ns") == stat.st_mtime_ns
            and isinstance(shard_name, str)
        )
        record = None
        if isinstance(shard_name, str):
            try:
                record = json.loads((files_root / shard_name).read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
                record = None
        if isinstance(record, dict) and all(isinstance(record.get(key), list) for key in ("decls", "defs", "types")):
            file_records[rel] = record
            if not unchanged:
                pending.append(rel)
        else:
            pending.append(rel)
    removed = sorted(set(entries) - current) if cache_valid else []
    if not cache_valid:
        pending = sorted(current)
        file_records = {}
    return {
        "manifest": manifest if cache_valid else None,
        "config_hash": config_hash,
        "files_root": files_root,
        "file_records": file_records,
        "pending": pending,
        "removed": removed,
        "cache_valid": cache_valid,
        "current": sorted(current),
    }


def _source_texts(root: Path, model: object, paths: list[str]) -> dict[str, str]:
    return {
        rel: (root / rel).read_text(encoding="utf-8", errors="replace")
        for rel in paths
    }


def _fresh_parse_records(root: Path, model: object, paths: list[str]) -> dict[str, dict]:
    texts = _source_texts(root, model, paths)
    from .c_parser import scan_source

    known_records: list[dict] = []
    for text in texts.values():
        parsed = scan_source(text)
        if parsed is not None:
            known_records.extend(parsed.get("types", []))
    return {rel: _parse_source_records(rel, texts[rel], known_records) for rel in paths}


def _write_index(root: Path, model: object, file_records: dict[str, dict], states: dict[str, dict]) -> None:
    manifest_path, files_root = _index_paths(root)
    entries: dict[str, dict] = {}
    for rel in sorted(file_records):
        state = states[rel]
        shard_name = f"{digest(rel)[:32]}.json"
        atomic_write(files_root / shard_name, json_text(file_records[rel]))
        entries[rel] = {
            "size": state["size"],
            "mtime_ns": state["mtime_ns"],
            "fingerprint": state["fingerprint"],
            "shard": shard_name,
        }
    atomic_write(manifest_path, json_text({
        "schema": _INDEX_SCHEMA,
        "parser": _INDEX_PARSER_VERSION,
        "config_hash": _index_config_hash(model),
        "tree_files": list_files(root, model),
        "tree_directories": list_directories(root, model),
        "files": entries,
    }))


def _refresh_index_tree_cache(root: Path, model: object) -> None:
    """Update the cheap project tree snapshot after creating an empty source directory."""
    manifest_path, _ = _index_paths(root)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return
    if not isinstance(manifest, dict) or manifest.get("schema") != _INDEX_SCHEMA or manifest.get("config_hash") != _index_config_hash(model):
        return
    manifest["tree_files"] = list_files(root, model)
    manifest["tree_directories"] = list_directories(root, model)
    atomic_write(manifest_path, json_text(manifest))


def _cached_project_tree(root: Path, model: object) -> tuple[list[str], list[str]] | None:
    manifest_path, _ = _index_paths(root)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(manifest, dict) or manifest.get("schema") != _INDEX_SCHEMA or manifest.get("config_hash") != _index_config_hash(model):
        return None
    files = manifest.get("tree_files")
    directories = manifest.get("tree_directories")
    if not isinstance(files, list) or not isinstance(directories, list):
        return None
    if not all(isinstance(item, str) for item in [*files, *directories]):
        return None
    return list(files), list(directories)


def _rebuild_index_locked(root: Path, model: object) -> dict:
    state = _read_index_state(root, model)
    pending = state["pending"]
    removed = state["removed"]
    records = dict(state["file_records"])
    manifest = state.get("manifest") if isinstance(state.get("manifest"), dict) else {}
    has_tree_cache = isinstance(manifest.get("tree_files"), list) and isinstance(manifest.get("tree_directories"), list)
    if not pending and not removed and state["cache_valid"] and has_tree_cache:
        return _aggregate_index(records, [], [], True, True)

    if not state["cache_valid"] or not records:
        records = _fresh_parse_records(root, model, state["current"])
    else:
        known_records = [item for record in records.values() for item in record.get("types", [])]
        parsed_pending = {
            rel: _parse_source_records(rel, text, known_records)
            for rel, text in _source_texts(root, model, pending).items()
        }
        old_type_hash = canonical_hash([records[rel].get("types", []) for rel in sorted(records)])
        next_records = {rel: record for rel, record in records.items() if rel not in removed}
        next_records.update(parsed_pending)
        new_type_hash = canonical_hash([next_records[rel].get("types", []) for rel in sorted(next_records)])
        # A changed typedef can affect files that were not edited. Reparse all files only in that case.
        records = _fresh_parse_records(root, model, state["current"]) if old_type_hash != new_type_hash else next_records

    states: dict[str, dict] = {}
    for rel in state["current"]:
        target = root / rel
        raw = target.read_bytes()
        stat = target.stat()
        states[rel] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "fingerprint": digest(raw)}
    _write_index(root, model, records, states)
    return _aggregate_index(records, [], [], True, True)


def _index_snapshot(root: Path, model: object, fresh: bool = False) -> dict:
    with _index_lock(root):
        state = _read_index_state(root, model)
        stale = bool(state["pending"] or state["removed"] or not state["cache_valid"])
        cached_paths = set(state["manifest"].get("files", {})) if isinstance(state.get("manifest"), dict) else set()
        manifest = state.get("manifest") if isinstance(state.get("manifest"), dict) else {}
        missing_tree_cache = not isinstance(manifest.get("tree_files"), list) or not isinstance(manifest.get("tree_directories"), list)
        has_new_file = any(path not in cached_paths for path in state["pending"])
        if fresh or missing_tree_cache or (stale and (not state["file_records"] or has_new_file or state["removed"])):
            return _rebuild_index_locked(root, model)
        return _aggregate_index(state["file_records"], state["pending"], state["removed"], not stale, state["cache_valid"])


def rebuild_index(path: str) -> dict:
    root = project_root(path)
    model = load_json(root / "efw.json")
    with _index_lock(root):
        return _rebuild_index_locked(root, model)


_SOURCE_LITERAL_RE = r"(?:[-+]?(?:0[xX][0-9A-Fa-f]+|\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)[uUlLfF]*|true|false)"


def _function_body_span(text: str, name: str, line: int) -> tuple[int, int] | None:
    line_start = 0
    for _ in range(max(0, line - 1)):
        line_start = text.find("\n", line_start) + 1
        if line_start == 0:
            return None
    match = re.search(rf"\b{re.escape(name)}\s*\(", text[line_start:])
    if not match:
        return None
    open_paren = line_start + match.end() - 1
    depth = 0
    close_paren = None
    for index in range(open_paren, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                close_paren = index
                break
    if close_paren is None:
        return None
    body_start = text.find("{", close_paren)
    if body_start < 0:
        return None
    depth = 0
    quote: str | None = None
    escaped = False
    for index in range(body_start, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in "'\"":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return body_start + 1, index
    return None


def _property_number(value: object) -> int | float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = float(value)
    except ValueError:
        return None
    return int(parsed) if parsed.is_integer() else parsed


def _source_literal(value: str, value_type: str) -> object | None:
    clean = value.rstrip("uUlLfF")
    if value_type == "bool":
        if clean in {"true", "1"}:
            return True
        if clean in {"false", "0"}:
            return False
        return None
    try:
        if value_type in {"i8", "u8", "i16", "u16", "i32", "u32"}:
            return int(clean, 0)
        if value_type == "f32":
            return float(clean)
    except ValueError:
        return None
    return None


def _source_properties(root: Path | None, source: dict) -> list[dict]:
    metadata = source.get("efw") if isinstance(source.get("efw"), dict) else {}
    if metadata.get("exposed") is not True:
        return []
    declarations = metadata.get("properties") if isinstance(metadata.get("properties"), list) else []
    if not declarations or root is None:
        return []
    file_name = str(source.get("file", ""))
    target = safe_path(root, file_name)
    text = target.read_text(encoding="utf-8", errors="replace")
    span = _function_body_span(text, str(source.get("name", "")), int(source.get("line", 1)))
    body_start, body_end = span if span else (0, 0)
    body = text[body_start:body_end] if span else ""
    properties: list[dict] = []
    for declaration in declarations:
        if not isinstance(declaration, dict) or not isinstance(declaration.get("name"), str):
            continue
        name = declaration["name"]
        variable = str(declaration.get("variable") or name)
        declared_type = str(declaration.get("type", "i32"))
        value_type = declared_type if declared_type in {"bool", "i8", "u8", "i16", "u16", "i32", "u32", "f32"} else _port_value_type(declared_type)
        pattern = re.compile(rf"(?<![A-Za-z0-9_])(?:[A-Za-z_]\w*\s*(?:->|\.)\s*)?{re.escape(variable)}\s*=\s*(?P<value>{_SOURCE_LITERAL_RE})(?!\s*=)")
        matches = list(pattern.finditer(body))
        item = {
            "name": name,
            "label": str(declaration.get("label", name)),
            "type": declared_type,
            "value_type": value_type,
            "min": _property_number(declaration.get("min")),
            "max": _property_number(declaration.get("max")),
            "step": _property_number(declaration.get("step")),
            "unit": declaration.get("unit"),
            "hint": declaration.get("hint"),
            "variable": variable,
            "file": file_name,
            "function": source.get("name"),
        }
        if len(matches) != 1:
            item["status"] = "missing" if not matches else "ambiguous"
            item["value"] = None
            properties.append(item)
            continue
        match = matches[0]
        value_text = match.group("value")
        item["status"] = "ok"
        item["value"] = _source_literal(value_text, value_type)
        item["line"] = text.count("\n", 0, body_start + match.start("value")) + 1
        item["col"] = (body_start + match.start("value")) - text.rfind("\n", 0, body_start + match.start("value"))
        item["_start"] = body_start + match.start("value")
        item["_end"] = body_start + match.end("value")
        properties.append(item)
    return properties


def _function_cards(decls: dict[str, list[dict]], defs: dict[str, list[dict]], root: Path | None = None) -> list[dict]:
    """把源码实现整理成 UI 可直接生成节点卡片的稳定记录。"""
    cards: list[dict] = []
    for name in sorted(defs):
        source = defs[name][0]
        card = {
            "name": name,
            "return_type": source["ret"],
            "value_type": source.get("value_type", _port_value_type(source["ret"])),
            "params": source.get("param_specs", []),
            "file": source["file"],
            "scope": source.get("scope", ""),
            "line": source["line"],
            "kind": source["kind"],
            "storage": source.get("storage", []),
            **({"property_accesses": source["property_accesses"]} if source.get("property_accesses") else {}),
        }
        properties = _source_properties(root, source)
        metadata = source.get("efw") if isinstance(source.get("efw"), dict) else {}
        annotation = metadata.get("function") if isinstance(metadata.get("function"), dict) else {}
        if metadata.get("exposed") is True:
            card["efw"] = {"exposed": True, **annotation}
        if properties:
            card["properties"] = properties
        cards.append(card)
    return cards


