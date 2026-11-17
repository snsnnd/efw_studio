"""项目业务：CRUD、文件读写、revision、模板最小检查、analyze。"""
from __future__ import annotations

import json
import math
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
from .registry import COMPONENTS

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

def _signature_diagnostics(decls: dict[str, list[dict]], defs: dict[str, list[dict]]) -> list[dict]:
    diagnostics: list[dict] = []
    seen: set[tuple[str, int, str]] = set()

    def add(file: str, line: int, message: str, hint: str) -> None:
        key = (file, line, message)
        if key in seen:
            return
        seen.add(key)
        diagnostics.append({"level": "error", "at": f"{file}:{line}", "message": message,
                            "hint": hint, "file": file, "line": line})

    for name, ds in decls.items():
        impls = defs.get(name, [])
        for d in ds:
            if any(x["ret"] == d["ret"] and x["params"] == d["params"] for x in impls):
                continue
            if not impls:
                add(d["file"], d["line"],
                    f"{name} 在 {d['file']}:{d['line']} 声明，但没有任何 .c 提供实现",
                    "在 src/ 或 board/ 下补上同名定义，或删除这条声明")
            else:
                first = impls[0]
                diff_ret = first["ret"] != d["ret"]
                diff_params = first["params"] != d["params"]
                reason = "返回类型与参数列表" if diff_ret and diff_params else "返回类型" if diff_ret else "参数列表"
                add(first["file"], first["line"],
                    f"{name} 的定义与 {d['file']}:{d['line']} 的声明不一致（{reason}）",
                    "让声明与定义保持一致：改其中一处，使返回类型与参数完全相同")
    for name, xs in defs.items():
        for extra in xs[1:]:
            first = xs[0]
            first_path = first.get("preprocessor_branch", ())
            extra_path = extra.get("preprocessor_branch", ())
            conditional_alternative = (
                first.get("file") == extra.get("file")
                and first_path
                and extra_path
                and len(first_path) == len(extra_path)
                and first_path[:-1] == extra_path[:-1]
                and first_path[-1] != extra_path[-1]
            )
            if conditional_alternative:
                continue
            add(extra["file"], extra["line"],
                f"{name} 重复定义（首次在 {xs[0]['file']}:{xs[0]['line']}）",
                "删除多余的定义")
    return diagnostics


def project_root(path: str) -> Path:
    root = Path(path).expanduser().resolve()
    if root.is_file() and root.name == "efw.json":
        root = root.parent
    return root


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


def import_stm32_project(path: str) -> dict:
    """原地导入 CubeMX/Keil 工程，仅新增 efw.json，不复制或改写原工程文件。"""
    root, ioc, uvprojx = _find_stm32_project(path)
    manifest = root / "efw.json"
    if manifest.exists():
        raise ServiceError("CONFLICT", "该目录已有 efw.json，请直接打开现有 EFW 项目")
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
    platform = {
        "kind": "stm32",
        "generator": "STM32CubeMX" if ioc else "Keil",
        "ioc": ioc.relative_to(root).as_posix() if ioc else None,
        "keil_project": uvprojx.relative_to(root).as_posix() if uvprojx else None,
        "device": ioc_values.get("Mcu.Name") or ioc_values.get("ProjectManager.DeviceId") or str(keil.get("target") or ""),
        "cube_version": ioc_values.get("MxCube.Version", ""),
        "toolchain": ioc_values.get("ProjectManager.TargetToolchain", "") or ("Keil" if uvprojx else ""),
        "source_roots": visible_roots,
        "scan_roots": scan_roots,
        "include_roots": keil.get("include_roots", []),
    }
    model = {"version": 1, "name": _import_name(root, ioc_values, keil), "platform": platform}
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
    model_version = version if isinstance(version, int) and not isinstance(version, bool) else None
    mode = "v2" if model_version == 2 else "legacy" if model_version == 1 else "unsupported"
    from .studio.layout import empty_layout, read_layout

    layout_read = read_layout(root, model) if model_version == 2 else None
    layout_view = (
        {
            "layout": layout_read.data,
            "layout_revision": layout_read.revision,
            "layout_error": layout_read.error,
            "layout_warnings": list(layout_read.warnings),
        }
        if layout_read is not None
        else {
            "layout": empty_layout(),
            "layout_revision": "",
            "layout_error": None,
            "layout_warnings": [],
        }
    )
    index = _index_snapshot(root, model)
    decls, defs = index["decls"], index["defs"]
    tree = _cached_project_tree(root, model)
    files, directories = tree if tree is not None else (list_files(root, model), list_directories(root, model))
    return {
        "path": str(root),
        "name": name if isinstance(name, str) else root.name,
        "model": model,
        "model_version": model_version,
        "mode": mode,
        **layout_view,
        "capabilities": {"blueprint_save": model_version == 2, "layout": model_version == 2},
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
    atomic_write(root / "efw.json", json_text({"version": 1, "name": name}))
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


def _generated_runtime_manifest(model: dict) -> dict:
    """Return model-only task/topic metadata without exposing generated C state."""
    components = model.get("components")
    if not isinstance(components, list):
        components = []

    def positive_int(value: object) -> int | None:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        try:
            if not math.isfinite(value):
                return None
        except (OverflowError, TypeError):
            return None
        if value < 1 or int(value) != value:
            return None
        return int(value)

    tick_ms = positive_int(model.get("tick_ms"))
    tasks: list[dict] = []
    topic_nodes: list[tuple[dict, dict, str | None]] = []
    endpoints: dict[str, dict[str, list[str]]] = {}

    for node in components:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            continue
        node_id = node["id"]
        node_type = node.get("type")
        if not isinstance(node_type, str):
            continue
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        if node_type in {"task.init", "task.tick"}:
            tasks.append({
                "id": node_id,
                "type": node_type,
                "parent": node.get("parent") if isinstance(node.get("parent"), str) else None,
                "period_ms": positive_int(props.get("period_ms", 10)) if node_type == "task.tick" else None,
            })
        if node_type in {"event.publisher", "event.subscriber"}:
            topic = props.get("topic") if isinstance(props.get("topic"), str) else None
            if topic:
                role = "publishers" if node_type == "event.publisher" else "subscribers"
                endpoints.setdefault(topic, {"publishers": [], "subscribers": []})[role].append(node_id)
        if node_type == "event.topic":
            topic = props.get("topic") if isinstance(props.get("topic"), str) else None
            topic_nodes.append((node, props, topic))

    topics: list[dict] = []
    for node, props, topic in topic_nodes:
        linked = endpoints.get(topic or "", {"publishers": [], "subscribers": []})
        topics.append({
            "id": node["id"],
            "name": topic,
            "payload_type": props.get("payload_type") if isinstance(props.get("payload_type"), str) else "void",
            "payload_c_type": props.get("payload_c_type") if isinstance(props.get("payload_c_type"), str) else None,
            "publishers": list(linked["publishers"]),
            "subscribers": list(linked["subscribers"]),
        })

    return {"tick_ms": tick_ms, "tasks": tasks, "topics": topics}


def analyze(path: str, model: object) -> dict:
    """校验 efw.json 结构 + 模型 schema（§6.8）+ C 函数签名扫描；at 用 <文件>:<行> 或 <文件>/<字段>。"""
    root = project_root(path)
    if not (root / "efw.json").is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    diagnostics: list[dict] = []
    if not isinstance(model, dict):
        diagnostics.append(
            {"level": "error", "at": "efw.json", "message": "efw.json 顶层必须是对象", "hint": "检查整个文件是否是一个 JSON 对象"}
        )
    else:
        if "version" not in model:
            diagnostics.append(
                {"level": "error", "at": "efw.json/version", "message": "缺少 version 字段", "hint": "恢复为 \"version\": 1"}
            )
        elif model["version"] != 1:
            diagnostics.append(
                {"level": "error", "at": "efw.json/version", "message": f"version 必须是 1，当前是 {model['version']!r}", "hint": "恢复为 \"version\": 1"}
            )
        name = model.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            diagnostics.append(
                {"level": "error", "at": "efw.json/name", "message": "name 须以小写字母开头，只含小写字母、数字、下划线，最长 24 个字符", "hint": "例如 blink_demo；创建后不可改（会用作 C 标识符）"}
            )
    index = _index_snapshot(root, model if isinstance(model, dict) else {}, fresh=True)
    decls, defs = index["decls"], index["defs"]
    known_fns = {*decls, *defs}
    function_cards = _function_cards(decls, defs, root)
    diagnostics += _model_diagnostics(model if isinstance(model, dict) else {}, known_fns, {f["name"]: f for f in function_cards})
    diagnostics += _source_property_diagnostics(function_cards)
    diagnostics += _signature_diagnostics(decls, defs)
    ok = not any(d["level"] == "error" for d in diagnostics)
    return {
        "ok": ok,
        "hash": canonical_hash(model),
        "diagnostics": diagnostics,
        "functions": function_cards,
        "types": index["types"],
        "runtime_manifest": _generated_runtime_manifest(model if isinstance(model, dict) else {}),
    }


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


# ---- 生成（generated/ 归工具：预览 → token → 提交两阶段）----

_GENERATED_HEADER = "/* 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。 */\n"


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


def _scan_types(root: Path, model: object | None = None) -> list[dict]:
    """Extract named struct/union fields without guessing their target ABI."""
    from .c_parser import scan_source

    records: list[dict] = []
    for rel in list_files(root, model, scan=True):
        parsed = scan_source(safe_path(root, rel).read_text(encoding="utf-8", errors="replace"))
        if parsed is None:
            continue
        parent = PurePosixPath(rel).parent.as_posix()
        scope = "" if parent == "." else parent
        for record in parsed["types"]:
            records.append({**record, "file": rel, "scope": scope})
    return sorted(records, key=lambda item: (item["name"], item["file"], item["line"]))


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


def _is_exposed_function(source: object) -> bool:
    return isinstance(source, dict) and isinstance(source.get("efw"), dict) and source["efw"].get("exposed") is True


def _exposed_card(cards: dict[str, dict], name: object) -> dict | None:
    source = cards.get(name) if isinstance(name, str) else None
    return source if _is_exposed_function(source) else None


def _source_property_diagnostics(function_cards: list[dict]) -> list[dict]:
    diagnostics: list[dict] = []
    for function in function_cards:
        for prop in function.get("properties", []):
            if prop.get("status") == "ok":
                continue
            status = "找不到唯一赋值" if prop.get("status") == "missing" else "找到多个赋值"
            file_name = str(prop.get("file", function.get("file", "")))
            line = int(prop.get("line", function.get("line", 1)))
            diagnostics.append({
                "level": "error",
                "at": f"{file_name}:{line}",
                "message": f"源码属性 {function.get('name')}.{prop.get('name')} {status}",
                "hint": "在函数实现中保留一个简单的字面量初始化或字段赋值",
                "file": file_name,
                "line": line,
            })
    return diagnostics


def _format_source_property(value: object, value_type: str) -> str:
    if value_type == "bool":
        return "true" if value else "false"
    if value_type == "f32":
        text = f"{float(value):.9g}"
        return text if "." in text or "e" in text.lower() else f"{text}.0"
    return str(int(value))


def set_source_property(path: str, function: str, property: str, value: object, rev: str) -> dict:
    """Change the literal bound to an @efw.property in the C implementation."""
    if not isinstance(function, str) or not function or not isinstance(property, str) or not property:
        raise ServiceError("BAD_PARAMS", "function 和 property 必须是非空字符串")
    root = project_root(path)
    model = load_json(root / "efw.json")
    index = _index_snapshot(root, model, fresh=True)
    decls, defs = index["decls"], index["defs"]
    cards = _function_cards(decls, defs, root)
    card = next((item for item in cards if item.get("name") == function), None)
    if not card:
        raise ServiceError("NOT_FOUND", f"未找到函数：{function}")
    prop = next((item for item in card.get("properties", []) if item.get("name") == property), None)
    if not prop:
        raise ServiceError("NOT_FOUND", f"函数 {function} 没有属性：{property}")
    if prop.get("status") != "ok" or not isinstance(prop.get("_start"), int) or not isinstance(prop.get("_end"), int):
        raise ServiceError("BAD_MODEL", f"属性 {property} 没有唯一的简单源码赋值，未修改文件")
    value_type = str(prop.get("value_type", ""))
    valid = isinstance(value, bool) if value_type == "bool" else (
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
        and (value_type == "f32" or float(value).is_integer())
    )
    if not valid:
        raise ServiceError("BAD_PARAMS", f"属性 {property} 的值类型不匹配：需要 {value_type}")
    minimum = prop.get("min")
    maximum = prop.get("max")
    numeric = float(value) if not isinstance(value, bool) else None
    if numeric is not None:
        if isinstance(minimum, (int, float)) and numeric < minimum:
            raise ServiceError("BAD_PARAMS", f"属性 {property} 不能小于 {minimum}")
        if isinstance(maximum, (int, float)) and numeric > maximum:
            raise ServiceError("BAD_PARAMS", f"属性 {property} 不能大于 {maximum}")
        step = prop.get("step")
        if isinstance(step, (int, float)) and step > 0:
            origin = minimum if isinstance(minimum, (int, float)) else 0
            quotient = (numeric - float(origin)) / float(step)
            if abs(quotient - round(quotient)) > 1e-9:
                raise ServiceError("BAD_PARAMS", f"属性 {property} 必须按 {step} 的步进填写")
    file_name = str(card.get("file", ""))
    _check_name(file_name, root, model, for_write=True)
    target = safe_path(root, file_name)
    current = target.read_text(encoding="utf-8", errors="replace")
    current_revision = revision_of(current)
    if rev != current_revision:
        raise ServiceError("CONFLICT", f"{file_name} 已被外部修改，请重新载入后再修改属性")
    start, end = int(prop["_start"]), int(prop["_end"])
    if start < 0 or end > len(current) or start >= end:
        raise ServiceError("CONFLICT", f"属性 {property} 的源码位置已变化，请重新分析项目")
    updated = current[:start] + _format_source_property(value, value_type) + current[end:]
    saved = write_file(path, file_name, updated, current_revision)
    _index_snapshot(root, model, fresh=True)
    refreshed = open_project(path)
    return {"file": saved, "functions": refreshed["functions"]}


def _c_literal(value: object, value_type: str) -> str | None:
    if isinstance(value, bool):
        return "1" if value else "0"
    if not isinstance(value, (int, float)):
        return None
    if value_type == "f32":
        text = f"{float(value):.9g}"
        if "." not in text and "e" not in text.lower():
            text += ".0"
        return f"{text}f"
    if value_type in {"i8", "u8", "i16", "u16", "i32", "u32", "bool"}:
        return str(int(value))
    return None


def _c_function_declaration(source: dict) -> str | None:
    if "static" in source.get("storage", []):
        return None
    params = source.get("params", [])
    if not isinstance(params, list):
        return None
    if not params:
        param_text = "void"
    else:
        parts: list[str] = []
        for index, param in enumerate(params):
            if not isinstance(param, dict):
                return None
            param_type = str(param.get("type", "")).strip()
            if not param_type or param.get("value_type") == "unknown" and not param.get("context"):
                return None
            parts.append(f"{param_type} {param.get('name') or f'arg{index}'}")
        param_text = ", ".join(parts)
    return f"extern {source['return_type']} {source['name']}({param_text});"


def _header_include_name(header: str, model: object) -> str:
    include_roots = _platform(model).get("include_roots")
    if isinstance(include_roots, list):
        for root in include_roots:
            if isinstance(root, str) and header.startswith(f"{root}/"):
                return header[len(root) + 1:]
    return header.split("/", 1)[1] if "/" in header else header


def _c_identifier(value: object, fallback: str = "item") -> str:
    text = re.sub(r"[^A-Za-z0-9_]", "_", str(value))
    if not text or text[0].isdigit():
        text = f"{fallback}_{text}" if text else fallback
    return text


def _gpio_output_expression(node: dict) -> str | None:
    if node.get("type") != "hal.gpio_in":
        return None
    props = node.get("props") if isinstance(node.get("props"), dict) else {}
    port = props.get("port", "GPIOA")
    pin = props.get("pin", 0)
    active_state = props.get("active_state", "reset")
    if (not isinstance(port, str) or not re.fullmatch(r"GPIO[A-Z]", port)
            or not isinstance(pin, int) or isinstance(pin, bool) or not 0 <= pin <= 15
            or active_state not in {"reset", "set"}):
        return None
    active_pin = "GPIO_PIN_SET" if active_state == "set" else "GPIO_PIN_RESET"
    return f"(HAL_GPIO_ReadPin({port}, GPIO_PIN_{pin}) == {active_pin})"


def _graph_machines(model: object) -> list[dict]:
    """把同一画布、同一 machine 属性的状态节点折叠成 machine 结构。"""
    if not isinstance(model, dict) or not isinstance(model.get("components"), list):
        return []
    components = [node for node in model["components"] if isinstance(node, dict) and isinstance(node.get("id"), str)]
    links = [link for link in model.get("links", []) if isinstance(link, dict)
             and isinstance(link.get("from"), str) and isinstance(link.get("to"), str)]
    by_id = {node["id"]: node for node in components}
    outgoing: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for link in links:
        source_id, _, source_port = link["from"].partition(".")
        target_id, _, target_port = link["to"].partition(".")
        outgoing.setdefault((source_id, source_port), []).append((target_id, target_port))

    def group_of(node: dict) -> tuple[object, str]:
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        return node.get("parent"), str(props.get("machine") or "main")

    groups: dict[tuple[object, str], list[dict]] = {}
    for node in components:
        if node.get("type") in {"state.state", "state.branch"}:
            groups.setdefault(group_of(node), []).append(node)

    machines: list[dict] = []
    for (scope, machine_id), group_nodes in groups.items():
        state_nodes = [node for node in group_nodes if node.get("type") == "state.state"]
        state_ids = {node["id"]: node["id"] for node in state_nodes}
        states = [
            {"id": state_ids[node["id"]], **({"label": node["label"]} if isinstance(node.get("label"), str) else {})}
            for node in state_nodes
        ]
        initial_node = next((node for node in state_nodes if (node.get("props") or {}).get("initial") == "yes"), None)
        transitions: list[dict] = []
        seen: set[tuple[str, str, str | None]] = set()

        def add_transition(source_id: str, target_id: str, event: object = None) -> None:
            event_name = event if isinstance(event, str) and event else None
            key = (source_id, target_id, event_name)
            if key in seen:
                return
            seen.add(key)
            transition = {"from": source_id, "to": target_id}
            if event_name:
                transition["on"] = event_name
            transitions.append(transition)

        for state_node in state_nodes:
            source_state = state_ids[state_node["id"]]
            for next_id, next_port in outgoing.get((state_node["id"], "run"), []):
                next_node = by_id.get(next_id)
                if not next_node or group_of(next_node) != (scope, machine_id):
                    continue
                if next_node.get("type") == "state.state" and next_port == "enter":
                    add_transition(source_state, state_ids[next_node["id"]])
                elif next_node.get("type") == "state.branch" and next_port == "in":
                    for branch_port in ("true", "false"):
                        event_key = "true_event" if branch_port == "true" else "false_event"
                        event_name = (next_node.get("props") or {}).get(event_key)
                        for target_id, target_port in outgoing.get((next_node["id"], branch_port), []):
                            target_node = by_id.get(target_id)
                            if target_node and group_of(target_node) == (scope, machine_id) \
                                    and target_node.get("type") == "state.state" and target_port == "enter":
                                add_transition(source_state, state_ids[target_node["id"]], event_name)

        machine = {
            "id": machine_id,
            "initial": state_ids[initial_node["id"]] if initial_node else (states[0]["id"] if states else ""),
            "states": states,
            "transitions": transitions,
        }
        machines.append(machine)
    return machines


def _state_machine_runtime(model: object) -> dict[str, list[str]]:
    """Generate event-postable switch/state loops; each step advances at most once."""
    graph_machines = _graph_machines(model)
    machines = graph_machines if graph_machines else (model.get("machines") if isinstance(model, dict) else None)
    if not isinstance(machines, list):
        return {"code": [], "step_calls": [], "hooks": []}
    code: list[str] = []
    step_calls: list[str] = []
    hooks: list[str] = []
    for machine in machines:
        if not isinstance(machine, dict) or not isinstance(machine.get("id"), str):
            continue
        machine_id = _c_identifier(machine["id"], "machine")
        states = [state for state in machine.get("states", []) if isinstance(state, dict) and isinstance(state.get("id"), str)]
        transitions = [transition for transition in machine.get("transitions", [])
                       if isinstance(transition, dict) and isinstance(transition.get("from"), str)
                       and isinstance(transition.get("to"), str)]
        if not states:
            continue
        state_order = [str(state["id"]) for state in states]
        state_ids = set(state_order)
        initial = str(machine.get("initial")) if machine.get("initial") in state_ids else str(states[0]["id"])
        state_type = f"efw_{machine_id}_state_t"
        state_const = {state_id: f"EFW_{machine_id.upper()}_{_c_identifier(state_id).upper()}" for state_id in state_order}
        events = sorted({str(transition["on"]) for transition in transitions if isinstance(transition.get("on"), str) and transition["on"]})
        code += [f"typedef enum {{", *[f"    {state_const[state_id]}," for state_id in state_order], f"}} {state_type};",
                 f"static {state_type} efw_{machine_id}_state = {state_const[initial]};"]
        for event_id in events:
            event_name = _c_identifier(event_id, "event")
            code.append(f"static volatile unsigned char efw_{machine_id}_event_{event_name};")
            hooks.append(f"void efw_{machine_id}_post_{event_name}(void);")
            code += [f"void efw_{machine_id}_post_{event_name}(void) {{",
                     f"    efw_{machine_id}_event_{event_name} = 1;", "}"]
        code += [f"static void efw_{machine_id}_step(void) {{", f"    switch (efw_{machine_id}_state) {{"]
        for state_id in state_order:
            code.append(f"        case {state_const[state_id]}:")
            state_transitions = [transition for transition in transitions if transition["from"] == state_id]
            conditional = [transition for transition in state_transitions if transition.get("on")]
            automatic = [transition for transition in state_transitions if not transition.get("on")]
            for index, transition in enumerate(conditional):
                event_name = _c_identifier(transition["on"], "event")
                keyword = "if" if index == 0 else "else if"
                target = state_const.get(str(transition["to"]))
                if not target:
                    continue
                code += [f"            {keyword} (efw_{machine_id}_event_{event_name}) {{",
                         f"                efw_{machine_id}_event_{event_name} = 0;",
                         f"                efw_{machine_id}_state = {target};", "            }"]
            if automatic and state_const.get(str(automatic[0]["to"])):
                code.append(f"            {'else ' if conditional else ''}efw_{machine_id}_state = {state_const[str(automatic[0]['to'])]};")
            code.append("            break;")
        code += ["        default:", f"            efw_{machine_id}_state = {state_const[initial]};", "            break;", "    }", "}"]
        step_calls.append(f"efw_{machine_id}_step();")
    return {"code": code, "step_calls": step_calls, "hooks": hooks}


def _component_branch_runtime(model: dict, root: Path, function_cards: list[dict]) -> dict[str, list[str]] | None:
    """Build the executable subset that contains logic.if control flow."""
    components = model.get("components")
    links = model.get("links")
    if not isinstance(components, list) or not isinstance(links, list):
        return None
    component_by_id = {node.get("id"): node for node in components
                       if isinstance(node, dict) and isinstance(node.get("id"), str)}
    cards = {card["name"]: card for card in function_cards}
    function_nodes: dict[str, tuple[dict, dict, dict]] = {}
    for node_id, node in component_by_id.items():
        binding = _function_binding(str(node.get("type")))
        if not binding:
            continue
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        function_name = props.get(binding.get("property"))
        source = _exposed_card(cards, function_name)
        if source:
            function_nodes[node_id] = (node, binding, source)

    outgoing: dict[tuple[str, str], list[str]] = {}
    data_sources: dict[str, str] = {}
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get("from"), str) or not isinstance(link.get("to"), str):
            continue
        source_ref = _runtime_ref(link["from"], components, "source")
        target_ref = _runtime_ref(link["to"], components, "target")
        source_id, _, source_port = source_ref.partition(".")
        target_id, _, _ = target_ref.partition(".")
        source_node = component_by_id.get(source_id)
        if not source_node or target_id not in component_by_id:
            continue
        output = next((port for port in _node_ports(source_node, "outputs", cards, components)
                       if port.get("name") == source_port), None)
        if not output and source_node.get("type") == "event.publisher" and source_port == "out":
            output = {"channel": "event", "value_type": "void"}
        if not output and source_node.get("type") == "event.publisher" and source_port == "payload":
            output = {"channel": "data", "value_type": "f32"}
        if not output:
            continue
        outgoing.setdefault((source_id, source_port), []).append(target_id)
        if output.get("channel") == "data":
            data_sources[target_ref] = source_ref

    records = _scan_types(root, model)
    record_by_name = {record["name"]: record for record in records}
    includes: set[str] = set()
    setup: list[str] = []
    tick: list[str] = []
    declarations: list[str] = []
    output_expr: dict[str, str] = {}
    emitted: set[str] = set()
    active: set[str] = set()
    failed = False

    referenced_gpio = set(data_sources.values())
    for node in component_by_id.values():
        expression = _gpio_output_expression(node)
        if expression and f"{node['id']}.value" in referenced_gpio:
            output_expr[f"{node['id']}.value"] = expression
            includes.add("main.h")

    def resolve_expr(ref: str, seen: set[str] | None = None) -> str | None:
        if ref in output_expr:
            return output_expr[ref]
        seen = seen or set()
        if ref in seen:
            return None
        seen.add(ref)
        source_ref = data_sources.get(ref)
        return resolve_expr(source_ref, seen) if source_ref else None

    def emit_function(node_id: str, indent: str) -> None:
        nonlocal failed
        if node_id in emitted:
            failed = True
            return
        node, binding, source = function_nodes[node_id]
        emitted.add(node_id)
        declaration = _c_function_declaration(source)
        if declaration and declaration not in declarations:
            declarations.append(declaration)
        context_param = next((param for param in source.get("params", [])
                              if isinstance(param, dict) and param.get("context")), None)
        context_vars: dict[str, str] = {}
        if context_param:
            context_type = str(context_param.get("context_type", ""))
            record = record_by_name.get(context_type)
            if not record:
                failed = True
                return
            header = str(record.get("file", ""))
            if header.endswith(".h"):
                includes.add(_header_include_name(header, model))
            context_var = f"{re.sub(r'[^A-Za-z0-9_]', '_', node_id)}_context"
            context_vars[node_id] = context_var
            setup.append(f"    {context_type} {context_var} = {{0}};")
            props = node.get("props") if isinstance(node.get("props"), dict) else {}
            for field in record.get("fields", []):
                if not isinstance(field, dict) or field.get("name") not in props:
                    continue
                literal = _c_literal(props[field["name"]], str(field.get("value_type", "unknown")))
                if literal is not None:
                    setup.append(f"    {context_var}.{field['name']} = {literal};")

        args: list[str] = []
        bound_params = _bound_data_params(source, binding)
        data_index = 0
        for param in source.get("params", []):
            if isinstance(param, dict) and param.get("context"):
                args.append(f"&{context_vars[node_id]}")
                continue
            if data_index >= len(bound_params):
                failed = True
                return
            param_name = str(bound_params[data_index].get("name") or f"arg{data_index}")
            expression = resolve_expr(f"{node_id}.{param_name}")
            if expression is None:
                failed = True
                return
            args.append(expression)
            data_index += 1

        call = f"{source['name']}({', '.join(args)})"
        if binding.get("return") == "data_output":
            output_port = str(binding.get("output", "output"))
            variable = f"{re.sub(r'[^A-Za-z0-9_]', '_', node_id)}_{output_port}"
            tick.append(f"{indent}{source['return_type']} {variable} = {call};")
            tick.append(f"{indent}(void){variable};")
            output_expr[f"{node_id}.{output_port}"] = variable
        else:
            tick.append(f"{indent}{call};")

    def emit(node_id: str, indent: str) -> None:
        nonlocal failed
        if failed or node_id in active:
            failed = True
            return
        node = component_by_id.get(node_id)
        if not node:
            failed = True
            return
        if node_id in emitted:
            return
        active.add(node_id)
        if node.get("type") == "logic.if":
            condition_ref = data_sources.get(f"{node_id}.condition")
            if condition_ref and resolve_expr(condition_ref) is None:
                condition_id, _, _ = condition_ref.partition(".")
                if condition_id in function_nodes and condition_id not in emitted and condition_id not in active:
                    emit(condition_id, indent)
            condition_expr = resolve_expr(condition_ref) if condition_ref else None
            if condition_expr is None:
                failed = True
            else:
                emitted.add(node_id)
                tick.append(f"{indent}if ({condition_expr}) {{")
                for target_id in outgoing.get((node_id, "true"), []):
                    emit(target_id, indent + "    ")
                tick.append(f"{indent}}} else {{")
                for target_id in outgoing.get((node_id, "false"), []):
                    emit(target_id, indent + "    ")
                tick.append(f"{indent}}}")
        elif node_id in function_nodes:
            emit_function(node_id, indent)
            for (source_id, _), target_ids in list(outgoing.items()):
                if source_id != node_id:
                    continue
                for target_id in target_ids:
                    emit(target_id, indent)
        elif node.get("type") == "task.tick":
            emitted.add(node_id)
            for (source_id, _), target_ids in list(outgoing.items()):
                if source_id != node_id:
                    continue
                for target_id in target_ids:
                    emit(target_id, indent)
        else:
            emitted.add(node_id)
            for (source_id, _), target_ids in list(outgoing.items()):
                if source_id != node_id:
                    continue
                for target_id in target_ids:
                    emit(target_id, indent)
        active.remove(node_id)

    task_ids = [node_id for node_id, node in component_by_id.items() if node.get("type") == "task.tick"]
    for task_id in task_ids:
        emit(task_id, "        ")
    if failed or not any(node_id in emitted for node_id in function_nodes):
        return None
    return {
        "includes": [f'#include "{item}"' for item in sorted(includes)],
        "declarations": declarations,
        "setup": setup,
        "tick": tick,
    }


def _scheduled_component_runtime(model: dict, root: Path, function_cards: list[dict]) -> dict[str, list[str]] | None:
    """Generate explicit init and periodic task chains for the current blueprint."""
    components = model.get("components")
    links = model.get("links")
    if not isinstance(components, list) or not isinstance(links, list):
        return None
    component_by_id = {node.get("id"): node for node in components
                       if isinstance(node, dict) and isinstance(node.get("id"), str)}
    cards = {card["name"]: card for card in function_cards}
    function_nodes: dict[str, tuple[dict, dict, dict]] = {}
    for node_id, node in component_by_id.items():
        binding = _function_binding(str(node.get("type")))
        if not binding:
            continue
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        function_name = props.get(binding.get("property"))
        source = _exposed_card(cards, function_name)
        if source:
            function_nodes[node_id] = (node, binding, source)

    successors: dict[str, list[str]] = {}
    data_sources: dict[str, str] = {}
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get("from"), str) or not isinstance(link.get("to"), str):
            continue
        source_ref = _runtime_ref(link["from"], components, "source")
        target_ref = _runtime_ref(link["to"], components, "target")
        source_id, _, source_port = source_ref.partition(".")
        target_id, _, _ = target_ref.partition(".")
        source_node = component_by_id.get(source_id)
        if not source_node or target_id not in component_by_id:
            continue
        output = next((port for port in _node_ports(source_node, "outputs", cards, components)
                       if port.get("name") == source_port), None)
        if not output and source_node.get("type") == "event.publisher" and source_port == "out":
            output = {"channel": "event", "value_type": "void"}
        if not output and source_node.get("type") == "event.publisher" and source_port == "payload":
            output = {"channel": "data", "value_type": "f32"}
        if output and output.get("channel") == "event":
            successors.setdefault(source_id, []).append(target_id)
        elif output and output.get("channel") == "data":
            data_sources[target_ref] = source_ref
            successors.setdefault(source_id, []).append(target_id)

    roots = [node_id for node_id, node in component_by_id.items()
             if node.get("type") in {"task.init", "task.tick"}]
    if not roots or not function_nodes:
        return None
    invalid = False

    def validate(root_id: str) -> None:
        nonlocal invalid
        visited: set[str] = set()
        active: set[str] = set()

        def visit(node_id: str) -> None:
            nonlocal invalid
            if node_id in active:
                invalid = True
                return
            if node_id in visited:
                return
            node = component_by_id.get(node_id)
            if not node:
                invalid = True
                return
            visited.add(node_id)
            active.add(node_id)
            if _function_binding(str(node.get("type"))) and node_id not in function_nodes:
                invalid = True
            for successor in successors.get(node_id, []):
                visit(successor)
            active.remove(node_id)

        visit(root_id)

    for root_id in roots:
        validate(root_id)
    if invalid:
        return None

    includes: set[str] = set()
    declarations: list[str] = []
    setup: list[str] = []
    prepared: set[str] = set()
    failed = False
    is_stm32 = _platform(model).get("kind") == "stm32"
    topic_by_name = {
        str(node.get("props", {}).get("topic")): node_id
        for node_id, node in component_by_id.items()
        if node.get("type") == "event.topic"
        and isinstance(node.get("props"), dict)
        and isinstance(node.get("props", {}).get("topic"), str)
        and node.get("props", {}).get("topic")
    }
    topic_symbols = {
        topic_id: _c_identifier(topic_id, "topic")
        for topic_id in topic_by_name.values()
    }
    topic_indexes = {
        topic_id: index
        for index, topic_id in enumerate(topic_symbols)
    }
    topic_payloads = {
        topic_id: (component_by_id[topic_id].get("props") if isinstance(component_by_id[topic_id].get("props"), dict) else {})
        for topic_id in topic_symbols
    }
    topic_descriptors: list[tuple[int, str, str]] = []
    if is_stm32:
        declarations.append("static const efw_app_generated_manifest_t efw_generated_manifest;")
    for topic_id, symbol in topic_symbols.items():
        props = topic_payloads[topic_id]
        if props.get("payload_type") == "record":
            payload_type = props.get("payload_c_type")
            payload_header = props.get("payload_c_header")
            publish_fn = props.get("payload_publish_fn")
            subscribe_fn = props.get("payload_subscribe_fn")
            if not all(isinstance(value, str) and value for value in (payload_type, payload_header, publish_fn, subscribe_fn)):
                failed = True
                continue
            includes.update({"robot_context.h", payload_header})
            declarations.append(f"static {payload_type} efw_topic_{symbol}_payload;")
            publish = f"{publish_fn}(&efw_topic_{symbol}_payload, RobotContext_Global()); "
            payload_size = f"sizeof({payload_type})"
        else:
            publish = ""
            payload_size = "0u"
        if is_stm32:
            topic_descriptors.append((topic_indexes[topic_id],
                                      str(props.get("topic", topic_id)),
                                      payload_size))
            declarations += [
                f"static volatile uint32_t efw_topic_{symbol}_sequence;",
                f"static void efw_topic_{symbol}_publish(void) {{",
                f"    {publish}",
                "#if EFW_ENABLE_EVENT",
                (f"    (void)efw_app_generated_topic_publish(&efw_generated_manifest, "
                 f"{topic_indexes[topic_id]}u, "
                 f"&efw_topic_{symbol}_payload, {payload_size});"
                 if props.get("payload_type") == "record" else
                 f"    (void)efw_app_generated_topic_publish(&efw_generated_manifest, "
                 f"{topic_indexes[topic_id]}u, 0, 0u);"),
                "#endif",
                "    efw_topic_" + symbol + "_sequence++;",
                "}",
            ]
        else:
            declarations += [
                f"static volatile uint32_t efw_topic_{symbol}_sequence;",
                f"static void efw_topic_{symbol}_publish(void) {{ {publish}efw_topic_{symbol}_sequence++; }}",
            ]

    for subscriber_id, subscriber in component_by_id.items():
        if subscriber.get("type") != "event.subscriber":
            continue
        props = subscriber.get("props") if isinstance(subscriber.get("props"), dict) else {}
        topic_id = topic_by_name.get(str(props.get("topic", "")))
        symbol = topic_symbols.get(topic_id or "")
        if symbol:
            declarations.append(
                f"static uint32_t efw_topic_{symbol}_seen_{_c_identifier(subscriber_id, 'subscriber')};"
            )

    def resolve_expr(ref: str, outputs: dict[str, str], seen: set[str] | None = None) -> str | None:
        if ref in outputs:
            return outputs[ref]
        seen = seen or set()
        if ref in seen:
            return None
        seen.add(ref)
        source_ref = data_sources.get(ref)
        return resolve_expr(source_ref, outputs, seen) if source_ref else None

    def prepare(node_id: str) -> tuple[dict, dict, dict] | None:
        if node_id in prepared:
            return function_nodes[node_id]
        node, binding, source = function_nodes[node_id]
        if any(isinstance(param, dict) and param.get("context") for param in source.get("params", [])):
            return None
        declaration = _c_function_declaration(source)
        if declaration and declaration not in declarations:
            declarations.append(declaration)
        prepared.add(node_id)
        return node, binding, source

    def emit_chain(root_id: str, indent: str) -> list[str]:
        nonlocal failed
        outputs: dict[str, str] = {}
        emitted: set[str] = set()
        active: set[str] = set()
        block: list[str] = []

        def emit(node_id: str, current_indent: str = indent) -> None:
            nonlocal failed
            if node_id in emitted:
                return
            if node_id in active:
                failed = True
                return
            node = component_by_id.get(node_id)
            if not node:
                failed = True
                return
            active.add(node_id)
            node_type = str(node.get("type"))
            if node_type == "event.topic":
                symbol = topic_symbols.get(node_id)
                if symbol:
                    block.append(f"{current_indent}efw_topic_{symbol}_publish();")
                active.remove(node_id)
                emitted.add(node_id)
                return
            if node_type == "event.subscriber":
                props = node.get("props") if isinstance(node.get("props"), dict) else {}
                symbol = topic_symbols.get(topic_by_name.get(str(props.get("topic", "")), ""))
                if symbol:
                    seen = f"efw_topic_{symbol}_seen_{_c_identifier(node_id, 'subscriber')}"
                    block.append(f"{current_indent}if (efw_topic_{symbol}_sequence != {seen}) {{")
                    block.append(f"{current_indent}    {seen} = efw_topic_{symbol}_sequence;")
                    topic_props = topic_payloads.get(topic_by_name.get(str(props.get("topic", "")), ""), {})
                    if topic_props.get("payload_type") == "record":
                        subscribe_fn = topic_props.get("payload_subscribe_fn")
                        if isinstance(subscribe_fn, str) and subscribe_fn:
                            block.append(f"{current_indent}    {subscribe_fn}(&efw_topic_{symbol}_payload, RobotContext_Global());")
                    for successor in successors.get(node_id, []):
                        emit(successor, current_indent + "    ")
                    block.append(f"{current_indent}}}")
                else:
                    for successor in successors.get(node_id, []):
                        emit(successor, current_indent)
                active.remove(node_id)
                emitted.add(node_id)
                return
            if node_id in function_nodes:
                prepared_function = prepare(node_id)
                if not prepared_function:
                    failed = True
                else:
                    _, binding, source = prepared_function
                    args: list[str] = []
                    for index, param in enumerate(source.get("params", [])):
                        param_name = str(param.get("name") or f"arg{index}")
                        expression = resolve_expr(f"{node_id}.{param_name}", outputs)
                        if expression is None:
                            failed = True
                            break
                        args.append(expression)
                    if not failed:
                        call = f"{source['name']}({', '.join(args)})"
                        if binding.get("return") == "data_output":
                            output_port = str(binding.get("output", "output"))
                            variable = f"{_c_identifier(node_id)}_{output_port}"
                            block.append(f"{current_indent}{source['return_type']} {variable} = {call};")
                            block.append(f"{current_indent}(void){variable};")
                            outputs[f"{node_id}.{output_port}"] = variable
                        else:
                            block.append(f"{current_indent}{call};")
            for successor in successors.get(node_id, []):
                emit(successor, current_indent)
            active.remove(node_id)
            emitted.add(node_id)

        emit(root_id)
        return block

    init_lines: list[str] = []
    tick_lines: list[str] = []
    scheduler_tasks: list[tuple[str, str, int]] = []
    for root_id in roots:
        node = component_by_id[root_id]
        block = emit_chain(root_id, "    " if is_stm32 or
                           node.get("type") == "task.init" else "        ")
        if node.get("type") == "task.init":
            init_lines.extend(block)
            continue
        if not is_stm32:
            tick_lines.extend(block)
            continue
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        period = props.get("period_ms", 10)
        period = int(period) if isinstance(period, (int, float)) and not isinstance(period, bool) else 10
        ident = _c_identifier(root_id, "task")
        task_fn = f"efw_generated_task_{ident}"
        scheduler_tasks.append((str(root_id), task_fn, period))
        declarations += [
            "",
            f"static efw_status_t {task_fn}(void *ctx) {{",
            "    (void)ctx;",
            *block,
            "    return EFW_OK;",
            "}",
        ]
        if is_stm32:
            includes.add("main.h")
            tick_lines += [
                "    {",
                f"        static uint32_t efw_last_{ident};",
                f"        if ((uint32_t)(efw_now - efw_last_{ident}) >= {period}U) {{",
                f"            efw_last_{ident} = efw_now;",
                f"            (void){task_fn}(0);",
                "        }",
                "    }",
            ]
        else:
            tick_lines.append(f"    (void){task_fn}(0);")
    if failed or not init_lines and not tick_lines:
        return None
    if is_stm32 and scheduler_tasks:
        declarations += [
            "",
            "#if EFW_ENABLE_SCHEDULER",
            "static const efw_scheduler_task_descriptor_t efw_generated_scheduler_tasks[] = {",
            *[
                (f"    {{ {json.dumps(name)}, {task_fn}, 0, "
                 f"{{ {period}U, 0u, 0u, EFW_SCHEDULER_CRITICALITY_NORMAL, "
                 "EFW_SCHEDULER_OVERRUN_RECORD, "
                 "EFW_SCHEDULER_CALLBACK_FAILURE_FAIL_TICK } },")
                for name, task_fn, period in scheduler_tasks
            ],
            "};",
            "#endif",
        ]
    if is_stm32 and topic_descriptors:
        declarations += [
            "",
            "static const efw_app_generated_topic_descriptor_t efw_generated_topics[] = {",
            *[
                f"    {{ {index}u, {json.dumps(name)}, {payload_size} }},"
                for index, name, payload_size in topic_descriptors
            ],
            "};",
        ]
    if is_stm32:
        declarations += [
            "",
            "static const efw_app_generated_manifest_t efw_generated_manifest = {",
            "#if EFW_ENABLE_SCHEDULER",
            ("    .scheduler_tasks = efw_generated_scheduler_tasks,"
             if scheduler_tasks else "    .scheduler_tasks = 0,"),
            (f"    .scheduler_task_count = {len(scheduler_tasks)}u,"
             if scheduler_tasks else "    .scheduler_task_count = 0u,"),
            "#else",
            "    .scheduler_tasks = 0,",
            "    .scheduler_task_count = 0u,",
            "#endif",
            ("    .topics = efw_generated_topics,"
             if topic_descriptors else "    .topics = 0,"),
            f"    .topic_count = {len(topic_descriptors)}u,",
            "};",
            "",
            "static const efw_app_generated_runtime_t efw_generated_runtime = {",
            ("    efw_component_init," if init_lines else "    0,"),
            "    efw_component_tick",
            "};",
            "",
            "const efw_app_generated_runtime_t *efw_component_runtime(void) {",
            "    return &efw_generated_runtime;",
            "}",
            "",
            "const efw_app_generated_manifest_t *efw_component_manifest(void) {",
            "    return &efw_generated_manifest;",
            "}",
            "",
            "efw_status_t efw_component_startup(void) {",
            "    efw_status_t status = efw_app_generated_init(&efw_generated_runtime);",
            "    if (status != EFW_OK) return status;",
            "#if EFW_ENABLE_SCHEDULER",
            "    if (efw_generated_manifest.scheduler_task_count != 0u) {",
            "        return efw_app_generated_register_scheduler_tasks(",
            "            &efw_generated_runtime, &efw_generated_manifest);",
            "    }",
            "#endif",
            "    return EFW_OK;",
            "}",
        ]
    return {
        "includes": [f'#include "{item}"' for item in sorted(includes)],
        "declarations": declarations,
        "setup": setup,
        "init": init_lines,
        "tick": tick_lines,
        "generated_manifest": is_stm32,
    }


def _component_runtime(model: dict, root: Path, function_cards: list[dict]) -> dict[str, list[str]] | None:
    """Build a synchronous component loop when the graph is executable."""
    components = model.get("components")
    if isinstance(components, list) and any(
        isinstance(node, dict) and (node.get("type") == "task.init"
                                    or (node.get("type") == "task.tick"
                                        and isinstance(node.get("props"), dict)
                                        and "period_ms" in node.get("props", {})))
        for node in components
    ):
        return _scheduled_component_runtime(model, root, function_cards)
    """Build a synchronous component loop when the graph is executable."""
    components = model.get("components")
    links = model.get("links")
    if not isinstance(components, list) or not isinstance(links, list):
        return None
    component_by_id = {node.get("id"): node for node in components if isinstance(node, dict) and isinstance(node.get("id"), str)}
    cards = {card["name"]: card for card in function_cards}
    function_nodes: dict[str, tuple[dict, dict, dict]] = {}
    for node_id, node in component_by_id.items():
        binding = _function_binding(str(node.get("type")))
        if not binding:
            continue
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        function_name = props.get(binding.get("property"))
        source = _exposed_card(cards, function_name)
        if source:
            function_nodes[node_id] = (node, binding, source)

    if any(node.get("type") == "logic.if" for node in component_by_id.values()):
        return _component_branch_runtime(model, root, function_cards)

    successors: dict[str, list[str]] = {}
    data_sources: dict[str, str] = {}
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get("from"), str) or not isinstance(link.get("to"), str):
            continue
        source_ref = _runtime_ref(link["from"], components, "source")
        target_ref = _runtime_ref(link["to"], components, "target")
        source_id, _, source_port = source_ref.partition(".")
        target_id, _, _ = target_ref.partition(".")
        source_node = component_by_id.get(source_id)
        if not source_node or target_id not in component_by_id:
            continue
        output = next((port for port in _node_ports(source_node, "outputs", cards, components) if port.get("name") == source_port), None)
        if not output and source_node.get("type") == "event.publisher" and source_port == "out":
            output = {"channel": "event", "value_type": "void"}
        if not output and source_node.get("type") == "event.publisher" and source_port == "payload":
            output = {"channel": "data", "value_type": "f32"}
        if output and output.get("channel") == "event":
            successors.setdefault(source_id, []).append(target_id)
        elif output and output.get("channel") == "data":
            data_sources[target_ref] = source_ref
            # A synchronous data edge is also an execution dependency. An explicit
            # event trigger remains useful for asynchronous/manual components, but
            # is not required for a normal function pipeline.
            successors.setdefault(source_id, []).append(target_id)

    ordered: list[str] = []
    visited: set[str] = set()
    invalid = False

    def visit(node_id: str) -> None:
        nonlocal invalid
        if node_id in visited:
            return
        visited.add(node_id)
        if _function_binding(str(component_by_id[node_id].get("type"))) and node_id not in function_nodes:
            invalid = True
            return
        if node_id in function_nodes:
            ordered.append(node_id)
        for successor in successors.get(node_id, []):
            visit(successor)

    for node_id, node in component_by_id.items():
        if node.get("type") == "task.tick":
            visit(node_id)
    if invalid or not ordered:
        return None

    records = _scan_types(root, model)
    record_by_name = {record["name"]: record for record in records}
    includes: set[str] = set()
    setup: list[str] = []
    tick: list[str] = []
    declarations: list[str] = []
    output_expr: dict[str, str] = {}
    context_vars: dict[str, str] = {}

    referenced_gpio = set(data_sources.values())
    for node in component_by_id.values():
        expression = _gpio_output_expression(node)
        if expression and f"{node['id']}.value" in referenced_gpio:
            output_expr[f"{node['id']}.value"] = expression
            includes.add("main.h")

    def resolve_expr(ref: str, seen: set[str] | None = None) -> str | None:
        if ref in output_expr:
            return output_expr[ref]
        seen = seen or set()
        if ref in seen:
            return None
        seen.add(ref)
        source_ref = data_sources.get(ref)
        return resolve_expr(source_ref, seen) if source_ref else None

    for node_id in ordered:
        node, binding, source = function_nodes[node_id]
        declaration = _c_function_declaration(source)
        if declaration and declaration not in declarations:
            declarations.append(declaration)
        context_param = next((param for param in source.get("params", []) if isinstance(param, dict) and param.get("context")), None)
        if context_param:
            context_type = str(context_param.get("context_type", ""))
            record = record_by_name.get(context_type)
            if not record:
                return None
            header = str(record.get("file", ""))
            if header.endswith(".h"):
                includes.add(_header_include_name(header, model))
            context_var = f"{re.sub(r'[^A-Za-z0-9_]', '_', node_id)}_context"
            context_vars[node_id] = context_var
            setup.append(f"    {context_type} {context_var} = {{0}};")
            props = node.get("props") if isinstance(node.get("props"), dict) else {}
            for field in record.get("fields", []):
                if not isinstance(field, dict) or field.get("name") not in props:
                    continue
                literal = _c_literal(props[field["name"]], str(field.get("value_type", "unknown")))
                if literal is not None:
                    setup.append(f"    {context_var}.{field['name']} = {literal};")

        args: list[str] = []
        bound_params = _bound_data_params(source, binding)
        data_index = 0
        for param in source.get("params", []):
            if isinstance(param, dict) and param.get("context"):
                args.append(f"&{context_vars[node_id]}")
                continue
            if data_index >= len(bound_params):
                return None
            param_name = str(bound_params[data_index].get("name") or f"arg{data_index}")
            expression = resolve_expr(f"{node_id}.{param_name}")
            if expression is None:
                return None
            args.append(expression)
            data_index += 1

        call = f"{source['name']}({', '.join(args)})"
        if binding.get("return") == "data_output":
            output_port = str(binding.get("output", "output"))
            variable = f"{re.sub(r'[^A-Za-z0-9_]', '_', node_id)}_{output_port}"
            tick.append(f"        {source['return_type']} {variable} = {call};")
            tick.append(f"        (void){variable};")
            output_expr[f"{node_id}.{output_port}"] = variable
        else:
            tick.append(f"        {call};")

    return {
        "includes": [f'#include "{item}"' for item in sorted(includes)],
        "declarations": declarations,
        "setup": setup,
        "tick": tick,
    }


def generate_preview(path: str) -> dict:
    """根据工程源码和蓝图生成文件内容与 token；不落盘。"""
    root = project_root(path)
    manifest = root / "efw.json"
    if not manifest.is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    model = load_json(manifest)
    name = model["name"] if isinstance(model, dict) and isinstance(model.get("name"), str) else "efw_app"
    index = _index_snapshot(root, model, fresh=True)
    decls, defs = index["decls"], index["defs"]
    function_cards = _function_cards(decls, defs, root)
    runtime = _component_runtime(model if isinstance(model, dict) else {}, root, function_cards)
    state_runtime = _state_machine_runtime(model)
    has = lambda n: bool(defs.get(n) or decls.get(n))  # noqa: E731
    if _platform(model).get("kind") == "stm32":
        pump_period_ms = model.get("tick_ms", 1) if isinstance(model, dict) else 1
        valid_pump_period = isinstance(pump_period_ms, (int, float)) and not isinstance(pump_period_ms, bool)
        if valid_pump_period:
            try:
                valid_pump_period = math.isfinite(float(pump_period_ms))
            except (OverflowError, TypeError):
                valid_pump_period = False
        if (not valid_pump_period or pump_period_ms < 1
                or int(pump_period_ms) != pump_period_ms):
            pump_period_ms = 1
        pump_period_ms = int(pump_period_ms)
        runtime_header = """/* 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。 */
#ifndef EFW_RUNTIME_H
#define EFW_RUNTIME_H

#define EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS %dU

void efw_component_tick(void);

#endif
""" % pump_period_ms
        if runtime and runtime.get("generated_manifest"):
            runtime_header = runtime_header.replace(
                "#define EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS %dU" % pump_period_ms,
                "#include \"efw/app/runtime.h\"\n\n"
                "#define EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS %dU" % pump_period_ms,
            )
            runtime_header = runtime_header.replace(
                "void efw_component_tick(void);",
                "void efw_component_tick(void);\n"
                "const efw_app_generated_runtime_t *efw_component_runtime(void);\n"
                "const efw_app_generated_manifest_t *efw_component_manifest(void);\n"
                "efw_status_t efw_component_startup(void);",
            )
        if state_runtime["hooks"]:
            runtime_header = runtime_header.replace("void efw_component_tick(void);", "\n".join([*state_runtime["hooks"], "", "void efw_component_tick(void);"]))
        runtime_lines = [_GENERATED_HEADER.rstrip("\n"), "#include <stdbool.h>", "#include <stdint.h>", '#include "efw_runtime.h"']
        if runtime:
            runtime_lines.extend(runtime["includes"])
            runtime_lines.extend(runtime["declarations"])
        runtime_lines.extend(state_runtime["code"])
        if runtime and runtime.get("init"):
            runtime_header = runtime_header.replace("void efw_component_tick(void);", "void efw_component_init(void);\nvoid efw_component_tick(void);")
            runtime_lines += ["", "void efw_component_init(void) {"]
            runtime_lines.extend(runtime["init"])
            runtime_lines.append("}")
        runtime_lines += ["", "void efw_component_tick(void) {"]
        if runtime and runtime.get("tick"):
            runtime_lines.append("    uint32_t efw_now = HAL_GetTick();")
        runtime_lines.extend(f"    {call}" if call.rstrip().endswith(";") else f"    {call};" for call in state_runtime["step_calls"])
        if runtime:
            runtime_lines.extend(line.replace("    ", "    static ", 1) if "_context = {0};" in line else line for line in runtime["setup"])
            runtime_lines.extend(runtime["tick"])
        else:
            runtime_lines.append("    /* 蓝图尚未形成可执行的 task.tick 组件链。 */")
        runtime_lines += ["}", ""]
        files = [
            {"name": "generated/efw_runtime.h", "content": runtime_header},
            {"name": "generated/efw_runtime.c", "content": "\n".join(runtime_lines)},
        ]
        token = digest(json.dumps(files, ensure_ascii=False, sort_keys=True))[:16]
        return {"token": token, "files": files}
    c_files = [rel for rel in list_files(root, model) if rel.endswith(".c")]

    main_lines = [
        _GENERATED_HEADER.rstrip("\n"),
        "#include <stddef.h>",
        "#include <stdbool.h>",
        "#include <stdint.h>",
    ]
    if runtime:
        main_lines.extend(runtime["includes"])
    if has("app_init") or has("app_tick"):
        main_lines.append('#include "app.h"')
    if runtime:
        main_lines.extend(runtime["declarations"])
    main_lines.extend(state_runtime["code"])
    if runtime and runtime.get("init"):
        main_lines += ["", "void efw_component_init(void) {"]
        main_lines.extend(runtime["init"])
        main_lines.append("}")
    main_lines += [
        "",
        "int main(void) {",
    ]
    if has("app_init"):
        main_lines.append("    app_init();")
    elif runtime and runtime.get("init"):
        main_lines.append("    efw_component_init();")
    if runtime:
        main_lines.extend(runtime["setup"])
    main_lines += [
        "    /* EFW USER BEGIN main_loop */",
        "    for (;;) {",
    ]
    main_lines.extend(f"        {call}" if call.rstrip().endswith(";") else f"        {call};" for call in state_runtime["step_calls"])
    if runtime:
        main_lines.extend(runtime["tick"])
    if has("app_tick"):
        main_lines.append("        app_tick();")
    main_lines += [
        "    }",
        "    /* EFW USER END main_loop */",
        "    return 0;",
        "}",
    ]
    cmake_lines = [
        "# 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。",
        "cmake_minimum_required(VERSION 3.13)",
        f"project({name} C)",
        f"add_executable({name}",
    ]
    cmake_lines += [f"    ${{CMAKE_CURRENT_SOURCE_DIR}}/../{rel}" for rel in c_files]
    cmake_lines += [
        "    ${CMAKE_CURRENT_SOURCE_DIR}/main.c",
        ")",
        f"target_include_directories({name} PRIVATE",
        "    ${CMAKE_CURRENT_SOURCE_DIR}/../src",
        "    ${CMAKE_CURRENT_SOURCE_DIR}/../board",
        ")",
    ]
    files = [
        {"name": "generated/main.c", "content": "\n".join(main_lines) + "\n"},
        {"name": "generated/CMakeLists.txt", "content": "\n".join(cmake_lines) + "\n"},
    ]
    token = digest(json.dumps(files, ensure_ascii=False, sort_keys=True))[:16]
    return {"token": token, "files": files}


def generate_commit(path: str, token: str) -> dict:
    """token 校验通过后原子写入 generated/。源码或模型变了 token 就失效（防旧预览覆盖新状态）。"""
    preview = generate_preview(path)
    if token != preview["token"]:
        raise ServiceError("CONFLICT", "预览已过期：src/、board/ 或 efw.json 在预览后有变化，请重新生成。")
    root = project_root(path)
    for f in preview["files"]:
        atomic_write(safe_path(root, f["name"]), f["content"])
    return {"files": [f["name"] for f in preview["files"]], "generated": list_generated(root)}


# ---- 模型 schema v1（蓝图的直接地基；全部字段可选，只有 version/name 必填）----

_MODEL_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_SIGNAL_TYPES = ("f32", "i16", "i32", "i8", "u16", "u32", "u8")


def _function_binding(node_type: str) -> dict | None:
    binding = COMPONENTS.get(node_type, {}).get("function_binding")
    return binding if isinstance(binding, dict) else None


def _bound_data_params(source: dict, binding: dict) -> list[dict]:
    params = [param for param in source.get("params", []) if isinstance(param, dict)]
    if binding.get("context") == "first_record_pointer" and params and params[0].get("context"):
        return params[1:]
    return params


def _module_ports(module_id: str, components: list[dict], direction: str, prefix: str = "") -> list[dict[str, str]]:
    ports: list[dict[str, str]] = []
    children = [child for child in components if isinstance(child, dict) and child.get("parent") == module_id]
    # Keep topic ports first so existing blueprints retain stable visual positions.
    for child in children:
        child_id = str(child.get("id"))
        child_type = child.get("type")
        child_props = child.get("props") if isinstance(child.get("props"), dict) else {}
        topic = str(child_props.get("topic", ""))
        value_type = str(child_props.get("payload_type", "void"))
        if direction == "outputs" and child_type == "event.publisher":
            ports.append({"name": f"publish_{prefix}{child_id}", "channel": "event", "value_type": value_type, "topic": topic})
            ports.append({"name": f"publish_{prefix}{child_id}_payload", "channel": "data", "value_type": value_type, "topic": topic})
        elif direction == "inputs" and child_type == "event.subscriber":
            ports.append({"name": f"subscribe_{prefix}{child_id}", "channel": "event", "value_type": value_type, "topic": topic})
            ports.append({"name": f"subscribe_{prefix}{child_id}_payload", "channel": "data", "value_type": value_type, "topic": topic})
    for child in children:
        child_id = str(child.get("id"))
        child_type = child.get("type")
        if child_type == "module":
            ports.extend(_module_ports(child_id, components, direction, f"{prefix}{child_id}_"))
            continue
        for port in COMPONENTS.get(str(child_type), {}).get(direction, []):
            if port.get("channel") != "event":
                continue
            ports.append({
                **port,
                "name": f"{direction[:-1] if direction == 'inputs' else 'output'}_{prefix}{child_id}_{port['name']}",
            })
    return ports


def _module_projection_ref(module_id: str, port: str, components: list[dict], role: str, prefix: str = "") -> str | None:
    """Resolve a module's projected event/data slot to its child runtime endpoint."""
    for child in components:
        if not isinstance(child, dict) or child.get("parent") != module_id:
            continue
        child_id = str(child.get("id"))
        child_type = child.get("type")
        if child_type == "event.publisher" and role == "source":
            if port == f"publish_{prefix}{child_id}":
                return f"{child_id}.out"
            if port == f"publish_{prefix}{child_id}_payload":
                return f"{child_id}.payload"
        if child_type == "event.subscriber" and role == "target":
            if port == f"subscribe_{prefix}{child_id}":
                return f"{child_id}.in"
            if port == f"subscribe_{prefix}{child_id}_payload":
                return f"{child_id}.payload"
        if child_type == "module" and port.startswith(prefix + child_id):
            nested = _module_projection_ref(child_id, port, components, role, f"{prefix}{child_id}_")
            if nested:
                return nested
        for child_port in COMPONENTS.get(str(child_type), {}).get("outputs" if role == "source" else "inputs", []):
            if child_port.get("channel") != "event":
                continue
            boundary = f"{('input' if role == 'target' else 'output')}_{prefix}{child_id}_{child_port['name']}"
            if port == boundary:
                return f"{child_id}.{child_port['name']}"
    return None


def _runtime_ref(ref: str, components: list[dict], role: str) -> str:
    node_id, _, port = ref.partition(".")
    node = next((item for item in components if isinstance(item, dict) and item.get("id") == node_id), None)
    if isinstance(node, dict) and node.get("type") == "module":
        return _module_projection_ref(node_id, port, components, role) or ref
    return ref


def _node_ports(node: dict, direction: str, function_cards: dict[str, dict] | None = None,
                components: list[dict] | None = None) -> list[dict[str, str]]:
    ctype = str(node.get("type"))
    if ctype == "module" and components is not None:
        return _module_ports(str(node.get("id")), components, direction)
    base = [dict(p) for p in COMPONENTS.get(ctype, {}).get(direction, [])]
    if ctype in {"event.publisher", "event.subscriber", "event.topic"}:
        node_props = node.get("props") if isinstance(node.get("props"), dict) else {}
        topic = str(node_props.get("topic", ""))
        value_type = str(node_props.get("payload_type", "void"))
        for port in base:
            port["topic"] = topic
            if port.get("channel") == "data" or ctype == "event.topic":
                port["value_type"] = value_type
    binding = _function_binding(ctype)
    prop = binding.get("property") if binding else None
    node_props = node.get("props") if isinstance(node.get("props"), dict) else {}
    source = _exposed_card(function_cards, node_props.get(prop, "")) if prop and function_cards else None
    if not source or not binding:
        return base
    if direction == "inputs" and binding.get("parameters") == "data_inputs":
        data_inputs = [{"name": str(p.get("name") or f"arg{i}"), "channel": "data",
                        "value_type": str(p.get("value_type") or _port_value_type(str(p.get("type", ""))))}
                       for i, p in enumerate(_bound_data_params(source, binding))]
        return [p for p in base if p.get("channel") == "event"] + data_inputs
    if direction == "outputs" and binding.get("return") == "data_output":
        output_name = binding.get("output")
        return [{**p, "value_type": str(source.get("value_type") or p.get("value_type", "unknown"))}
                if p.get("channel") == "data" and (not output_name or p.get("name") == output_name) else p for p in base]
    return base


def _model_diagnostics(model: dict, known_fns: set[str], function_cards: dict[str, dict] | None = None) -> list[dict]:
    diags: list[dict] = []

    def add(level: str, at: str, message: str, hint: str) -> None:
        diags.append({"level": level, "at": at, "message": message, "hint": hint})

    def as_list(field: str) -> list:
        v = model.get(field)
        if v is None:
            return []
        if not isinstance(v, list):
            add("error", f"efw.json/{field}", f"{field} 必须是数组", f"把 {field} 改成数组，或删除该字段")
            return []
        return v

    def check_id(value: object, at: str, what: str, taken: set[str]) -> bool:
        if not isinstance(value, str) or not _MODEL_ID_RE.match(value):
            add("error", at, f"{what} 的 id 必须以小写字母开头，只含小写字母、数字、下划线，最长 32 个字符", f"例如 value_counter；当前是 {value!r}")
            return False
        if value in taken:
            add("error", at, f"{what} 的 id 重复：{value}", "每个 id 在同一集合内必须唯一")
            return False
        taken.add(value)
        return True

    def is_num(v: object) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    signals = as_list("signals")
    signal_ids: set[str] = set()
    for i, s in enumerate(signals):
        base = f"efw.json/signals/{i}"
        if not isinstance(s, dict):
            add("error", base, "signal 必须是对象", "每个 signal 含 id、type；label/init 可选")
            continue
        check_id(s.get("id"), f"{base}/id", "signal", signal_ids)
        if s.get("type") not in _SIGNAL_TYPES:
            add("error", f"{base}/type", f"signal 的 type 必须是 {'、'.join(_SIGNAL_TYPES)} 之一", f"当前是 {s.get('type')!r}")
        if "init" in s and not is_num(s.get("init")):
            add("error", f"{base}/init", "init 必须是数字", "删除 init 或改成数字")
    used_signals: set[str] = set()

    events = as_list("events")
    event_ids: set[str] = set()
    for i, e in enumerate(events):
        if isinstance(e, dict):
            check_id(e.get("id"), f"efw.json/events/{i}/id", "event", event_ids)
        else:
            add("error", f"efw.json/events/{i}", "event 必须是对象", "每个 event 含 id；label 可选")

    flows = as_list("flows")
    flow_ids: set[str] = set()
    for i, f in enumerate(flows):
        base = f"efw.json/flows/{i}"
        if not isinstance(f, dict):
            add("error", base, "flow 必须是对象", "每个 flow 含 id、period_ms、steps")
            continue
        check_id(f.get("id"), f"{base}/id", "flow", flow_ids)
        if not is_num(f.get("period_ms")) or isinstance(f.get("period_ms"), bool) or f.get("period_ms", 0) < 1 or int(f.get("period_ms", 0)) != f.get("period_ms"):
            add("error", f"{base}/period_ms", "period_ms 必须是 ≥1 的整数（毫秒）", f"当前是 {f.get('period_ms')!r}")
        steps = f.get("steps")
        if not isinstance(steps, list) or not steps:
            add("error", f"{base}/steps", "steps 必须是非空数组", "至少放一个 step；暂时不用可先删除整个 flow")
            steps = []
        for j, st in enumerate(steps):
            sb = f"{base}/steps/{j}"
            if not isinstance(st, dict) or st.get("kind") not in ("set", "toggle", "call"):
                add("error", f"{sb}/kind", "step 的 kind 必须是 set、toggle 或 call", "set/toggle 针对 signal，call 调用 src/ 里的函数")
                continue
            if st["kind"] in ("set", "toggle"):
                target = st.get("signal")
                if not isinstance(target, str) or target not in signal_ids:
                    add("error", f"{sb}/signal", f"step 引用了未定义的 signal：{target!r}", f"可用的 signal：{'、'.join(sorted(signal_ids)) or '（尚未定义）'}")
                else:
                    used_signals.add(target)
                if st["kind"] == "set" and not is_num(st.get("value")):
                    add("error", f"{sb}/value", "set 的 value 必须是数字", "改成数字常量")
            else:
                fn = st.get("fn")
                if not isinstance(fn, str) or not fn:
                    add("error", f"{sb}/fn", "call 的 fn 必须是函数名字符串", "例如 gpio_led_toggle")
                elif fn not in known_fns:
                    add("error", f"{sb}/fn", f"未在 src/、board/ 中找到函数 {fn}", "先在源码里定义并保存，或改正函数名")

    machines = as_list("machines")
    machine_ids: set[str] = set()
    for i, m in enumerate(machines):
        base = f"efw.json/machines/{i}"
        if not isinstance(m, dict):
            add("error", base, "machine 必须是对象", "每个 machine 含 id、initial、states；transitions 可选")
            continue
        check_id(m.get("id"), f"{base}/id", "machine", machine_ids)
        states = m.get("states")
        state_ids: set[str] = set()
        if not isinstance(states, list) or not states:
            add("error", f"{base}/states", "states 必须是非空数组", "状态机至少要有一个状态")
            states = []
        for j, st in enumerate(states):
            if isinstance(st, dict):
                check_id(st.get("id"), f"{base}/states/{j}/id", "state", state_ids)
            else:
                add("error", f"{base}/states/{j}", "state 必须是对象", "每个 state 含 id；label 可选")
        if not isinstance(m.get("initial"), str) or m.get("initial") not in state_ids:
            add("error", f"{base}/initial", "initial 必须是本状态机已有的 state id", f"可用的状态：{'、'.join(sorted(state_ids)) or '（尚无状态）'}")
        transitions = m.get("transitions") or []
        if not isinstance(transitions, list):
            add("error", f"{base}/transitions", "transitions 必须是数组", "删除该字段或改成数组")
            transitions = []
        for j, t in enumerate(transitions):
            tb = f"{base}/transitions/{j}"
            if not isinstance(t, dict):
                add("error", tb, "transition 必须是对象", "每个 transition 含 from、to；on 可选")
                continue
            for side in ("from", "to"):
                v = t.get(side)
                if not isinstance(v, str) or v not in state_ids:
                    add("error", f"{tb}/{side}", f"transition 的 {side} 引用了不存在的状态：{v!r}", f"可用的状态：{'、'.join(sorted(state_ids)) or '（尚无状态）'}")
            on = t.get("on")
            if on is not None and (not isinstance(on, str) or on not in event_ids):
                add("error", f"{tb}/on", f"transition 的 on 引用了未定义的 event：{on!r}", f"可用的 event：{'、'.join(sorted(event_ids)) or '（尚未定义）'}")

    if "tick_ms" in model and (not is_num(model["tick_ms"]) or model["tick_ms"] < 1 or int(model["tick_ms"]) != model["tick_ms"]):
        add("error", "efw.json/tick_ms", "tick_ms 必须是 ≥1 的整数（毫秒）", f"当前是 {model['tick_ms']!r}")

    # ---- 架构图：components + links（Qt 方案的组件模型；契约见 registry.py）----
    components = as_list("components")
    component_ids: set[str] = set()
    node_types: dict[str, str] = {}
    parent_of: dict[str, str] = {}
    parent_records: list[tuple[int, str, str]] = []
    for i, cnode in enumerate(components):
        base = f"efw.json/components/{i}"
        if not isinstance(cnode, dict):
            add("error", base, "component 必须是对象", "每个 component 含 id、type；label/x/y/props 可选")
            continue
        cid = cnode.get("id") if check_id(cnode.get("id"), f"{base}/id", "component", component_ids) else None
        ctype = cnode.get("type")
        if not isinstance(ctype, str) or ctype not in COMPONENTS:
            add("error", f"{base}/type", f"未知的组件类型：{ctype!r}", f"可用的类型：{'、'.join(sorted(COMPONENTS))}")
            continue
        if cid:
            node_types[cid] = ctype
        if ctype == "module" and "source_dir" in cnode:
            source_dir = cnode.get("source_dir")
            parts = PurePosixPath(source_dir).parts if isinstance(source_dir, str) else ()
            configured_roots = [item for item in _platform(model).get("scan_roots", []) if isinstance(item, str)]
            root_names = {PurePosixPath(item).parts[0] for item in configured_roots if PurePosixPath(item).parts}
            root_names.update({"src", "board"} if not root_names else set())
            if (not isinstance(source_dir, str) or "\\" in source_dir or len(parts) < 2
                    or parts[0] not in root_names
                    or any(not re.match(r"^[A-Za-z0-9_-]+$", part) for part in parts)):
                roots_hint = "、".join(sorted(root_names)) or "src"
                add("error", f"{base}/source_dir", f"module 的 source_dir 必须位于已配置源码根目录（{roots_hint}）下", "例如 src/mod1；导入工程可使用 Core/Src")
        parent = cnode.get("parent")
        if parent is not None and cid:
            if not isinstance(parent, str) or not parent:
                add("error", f"{base}/parent", "parent 必须是非空字符串（父模块 id）", "根层级的组件删除该字段")
            else:
                parent_records.append((i, cid, parent))
        if "x" in cnode and not is_num(cnode["x"]):
            add("error", f"{base}/x", "x 必须是数字（画布坐标）", "删除该字段，让画布重新摆放")
        if "y" in cnode and not is_num(cnode["y"]):
            add("error", f"{base}/y", "y 必须是数字（画布坐标）", "删除该字段，让画布重新摆放")
        props = cnode.get("props")
        if props is not None and not isinstance(props, dict):
            add("error", f"{base}/props", "props 必须是对象", "删除该字段或改成对象")
            props = {}
        props = props or {}
        for p in COMPONENTS[ctype]["props"]:
            v = props.get(p["name"])
            if v is None:
                continue
            at = f"{base}/props/{p['name']}"
            if p["kind"] == "number" and not is_num(v):
                add("error", at, f"{p['label']} 必须是数字", f"当前是 {v!r}")
            elif p["kind"] == "number" and is_num(v):
                if "min" in p and v < p["min"]:
                    add("error", at, f"{p['label']} 不能小于 {p['min']}", f"当前是 {v!r}")
                if "max" in p and v > p["max"]:
                    add("error", at, f"{p['label']} 不能大于 {p['max']}", f"当前是 {v!r}")
                step = p.get("step")
                if isinstance(step, (int, float)) and not isinstance(step, bool) and step > 0:
                    origin = p.get("min", p.get("default", 0))
                    if isinstance(origin, (int, float)) and abs((float(v) - float(origin)) / float(step) - round((float(v) - float(origin)) / float(step))) > 1e-9:
                        add("error", at, f"{p['label']} 必须按 {step} 的步进填写", f"当前是 {v!r}")
            if p["kind"] in ("text", "select") and not isinstance(v, str):
                add("error", at, f"{p['label']} 必须是字符串", f"当前是 {v!r}")
            if p["kind"] == "select" and isinstance(v, str) and v not in p.get("options", []):
                add("error", at, f"{p['label']} 必须是 {'、'.join(p.get('options', []))} 之一", f"当前是 {v!r}")
            binding = _function_binding(ctype)
            if binding and p["name"] == binding.get("property"):
                if isinstance(v, str) and v and v not in known_fns:
                    add("error", at, f"未在 src/、board/ 中找到函数 {v}", "先在源码里定义并保存，或改正函数名")
                elif isinstance(v, str) and not v:
                    add("warn", at, f"{COMPONENTS[ctype]['label']} 尚未绑定函数", f"在属性面板填写 {p['label']}")
                elif isinstance(v, str) and v and function_cards:
                    source = function_cards.get(v, {})
                    if source and not _is_exposed_function(source):
                        add("error", at, f"函数 {v} 未使用 @efw.function 暴露给 Studio", "在函数前添加 @efw.function，或清空该绑定")
                        continue
                    if "static" in source.get("storage", []):
                        add("error", at, f"函数 {v} 是 static，不能从 generated/ 跨文件调用", "移除 static 或把调用逻辑留在原始源码文件中")
                    if binding.get("return") == "data_output" and source.get("value_type") in {"void", "unknown"}:
                        add("error", at, f"函数 {v} 的返回类型不能映射为数据端口", "让函数返回 PortContract 支持的值类型")
                    if binding.get("return") == "void" and source.get("value_type") != "void":
                        add("error", at, f"函数 {v} 必须返回 void，组件不会消费返回值", "把函数返回类型改为 void")
                    if binding.get("parameters") == "data_inputs" and any(p.get("value_type") == "unknown" for p in _bound_data_params(source, binding)):
                        add("error", at, f"函数 {v} 含有无法映射的参数类型", "把 C 参数改为 PortContract 支持的类型")

        if ctype in {"event.publisher", "event.subscriber", "event.topic"} and props.get("payload_type") == "record":
            for field, label in (
                ("payload_c_type", "C 记录类型"),
                ("payload_c_header", "记录头文件"),
                ("payload_publish_fn", "发布转换函数"),
                ("payload_subscribe_fn", "订阅转换函数"),
            ):
                value = props.get(field)
                if not isinstance(value, str) or not value.strip():
                    add(
                        "error",
                        f"{base}/props/{field}",
                        f"record 载荷必须填写{label}",
                        "为消息记录填写 C 类型、头文件和上下文转换函数",
                    )

        if ctype == "hal.gpio_in":
            port = props.get("port", "GPIOA")
            if isinstance(port, str) and not re.fullmatch(r"GPIO[A-Z]", port):
                add("error", f"{base}/props/port", "GPIO 端口必须是 GPIOA 到 GPIOZ 的形式", f"当前是 {port!r}")

    # 同一个 topic 的边界节点必须共享完整的载荷契约；生成器会以 topic 总线的配置为准。
    topic_contracts: dict[str, tuple[int, str, dict[str, object]]] = {}
    record_fields = ("payload_c_type", "payload_c_header", "payload_publish_fn", "payload_subscribe_fn")
    for i, cnode in enumerate(components):
        if not isinstance(cnode, dict) or cnode.get("type") not in {"event.publisher", "event.subscriber", "event.topic"}:
            continue
        props = cnode.get("props") if isinstance(cnode.get("props"), dict) else {}
        topic = props.get("topic")
        if not isinstance(topic, str) or not topic:
            continue
        payload_type = str(props.get("payload_type") or "void")
        previous = topic_contracts.get(topic)
        if previous is None:
            topic_contracts[topic] = (i, payload_type, props)
            continue
        previous_index, previous_type, previous_props = previous
        base = f"efw.json/components/{i}/props"
        if payload_type != previous_type:
            add(
                "error",
                f"{base}/payload_type",
                f"话题 {topic} 的载荷类型不一致：当前是 {payload_type}，组件 {previous_index} 是 {previous_type}",
                "让 publisher、event.topic 和 subscriber 使用同一个 payload_type",
            )
            continue
        if payload_type == "record":
            for field in record_fields:
                current = props.get(field)
                expected = previous_props.get(field)
                if current != expected:
                    add(
                        "error",
                        f"{base}/{field}",
                        f"话题 {topic} 的记录契约不一致：当前 {field} 与组件 {previous_index} 不同",
                        "让同一 topic 的 C 类型、头文件和转换函数完全一致",
                    )

    # 层级：普通子图和状态节点挂在 module 下；不得成环
    for i, cid, parent in parent_records:
        if parent not in component_ids:
            add("error", f"efw.json/components/{i}/parent", f"父容器不存在：{parent}", "parent 必须是同一个 components 列表里的模块 id")
            continue
        child_type = node_types.get(cid)
        parent_type = node_types.get(parent)
        if parent_type != "module":
            add("error", f"efw.json/components/{i}/parent", "父容器必须是业务模块（module）", "只有 module 组件可以容纳子蓝图")
            continue
        parent_of[cid] = parent
    for cid in list(parent_of):
        seen = {cid}
        cur = parent_of[cid]
        while cur:
            if cur in seen:
                add("error", f"efw.json/components/{components.index(next(c for c in components if isinstance(c, dict) and c.get('id') == cid))}/parent",
                    "parent 形成了环", "模块嵌套不能循环，把其中一层的 parent 改回根层级")
                break
            seen.add(cur)
            cur = parent_of.get(cur)

    # 状态组：state.run → state.enter，或 state.run → branch.in → branch.true/false → state.enter。
    links = as_list("links")
    component_index = {
        c.get("id"): i for i, c in enumerate(components)
        if isinstance(c, dict) and isinstance(c.get("id"), str)
    }
    component_by_id = {c.get("id"): c for c in components if isinstance(c, dict)}
    links_for_graph = [link for link in links if isinstance(link, dict)
                       and isinstance(link.get("from"), str) and isinstance(link.get("to"), str)]
    def state_group(cnode: dict) -> tuple[object, str]:
        if cnode.get("type") not in {"state.state", "state.branch"}:
            return (None, "")
        props = cnode.get("props") if isinstance(cnode.get("props"), dict) else {}
        return cnode.get("parent"), str(props.get("machine") or "main")

    state_groups: dict[tuple[object, str], list[dict]] = {}
    for cnode in components:
        if isinstance(cnode, dict) and cnode.get("type") in {"state.state", "state.branch"}:
            state_groups.setdefault(state_group(cnode), []).append(cnode)

    machine_scopes: dict[str, object] = {}
    for group_key in sorted(state_groups, key=lambda item: (str(item[0]), item[1])):
        machine_scope, machine_id = group_key
        group_nodes = state_groups[group_key]
        machine_index = component_index.get(group_nodes[0].get("id"))
        previous_scope = machine_scopes.setdefault(machine_id, machine_scope)
        if previous_scope != machine_scope:
            add("error", f"efw.json/components/{machine_index}", f"状态组名称重复且跨模块：{machine_id}", "为不同模块的状态组使用不同名称，避免生成的 C 符号冲突")
        for node in group_nodes:
            props = node.get("props") if isinstance(node.get("props"), dict) else {}
            if not _MODEL_ID_RE.match(str(props.get("machine") or "main")):
                node_index = component_index.get(node.get("id"))
                add("error", f"efw.json/components/{node_index}/props/machine", "状态组名称必须以小写字母开头，只含小写字母、数字、下划线，最长 32 个字符", f"当前是 {props.get('machine')!r}")
        state_nodes = [c for c in group_nodes if c.get("type") == "state.state"]
        branch_nodes = [c for c in group_nodes if c.get("type") == "state.branch"]
        if not state_nodes and machine_index is not None:
            add("error", f"efw.json/components/{machine_index}", "状态组至少需要一个 state.state", "在状态组中添加状态节点")
        state_ids: dict[str, str] = {}
        state_id_taken: set[str] = set()
        initial_count = 0
        for state in state_nodes:
            state_index = component_index.get(state.get("id"))
            state_id = state.get("id")
            state_at = f"efw.json/components/{state_index}/id"
            if not isinstance(state_id, str) or not _MODEL_ID_RE.match(state_id):
                add("error", state_at, "状态 id 必须以小写字母开头，只含小写字母、数字、下划线，最长 32 个字符", f"当前是 {state_id!r}")
            elif state_id in state_id_taken:
                add("error", state_at, f"状态 id 重复：{state_id}", "同一个状态机内每个状态 id 必须唯一")
            else:
                state_id_taken.add(state_id)
            state_ids[str(state.get("id"))] = str(state_id)
            props = state.get("props") if isinstance(state.get("props"), dict) else {}
            if props.get("initial") == "yes":
                initial_count += 1
        if state_nodes and initial_count != 1:
            add("error", f"efw.json/components/{machine_index}", "状态组必须且只能有一个初始状态", "把一个 state.state 的“初始状态”设为 yes，其余设为 no")
        for branch in branch_nodes:
            props = branch.get("props") if isinstance(branch.get("props"), dict) else {}
            branch_index = component_index.get(branch.get("id"))
            if not any(isinstance(props.get(prop), str) and props.get(prop) for prop in ("true_event", "false_event")):
                add("error", f"efw.json/components/{branch_index}", "事件分支至少需要一个事件条件", "填写成立事件或否事件；另一个出口可以保留为默认路径")
            for prop in ("true_event", "false_event"):
                event_name = props.get(prop)
                if isinstance(event_name, str) and event_name and not _MODEL_ID_RE.match(event_name):
                    add("error", f"efw.json/components/{branch_index}/props/{prop}", f"分支事件名不合法：{event_name}", "事件名只能包含小写字母、数字和下划线，并以小写字母开头")
        machine_links = []
        for link_index, link in enumerate(links_for_graph):
            source_id, _, source_port = link["from"].partition(".")
            target_id, _, target_port = link["to"].partition(".")
            source_node = component_by_id.get(source_id)
            target_node = component_by_id.get(target_id)
            if source_node and target_node and state_group(source_node) == group_key and state_group(target_node) == group_key:
                machine_links.append((link_index, source_id, source_port, target_id, target_port))

        outgoing = {}
        incoming = {}
        for item in machine_links:
            link_index, source_id, source_port, target_id, target_port = item
            outgoing.setdefault((source_id, source_port), []).append(item)
            incoming.setdefault((target_id, target_port), []).append(item)

        for state in state_nodes:
            state_id = str(state.get("id"))
            routes = outgoing.get((state_id, "run"), [])
            if len(routes) > 1:
                for link_index, *_ in routes[1:]:
                    add("error", f"efw.json/links/{link_index}/from", "一个状态的 run 只能有一个下游节点", "用一个 state.branch 汇总多个条件，不要让 state.run 分叉")
            for link_index, _, _, target_id, target_port in routes:
                target_type = component_by_id[target_id].get("type")
                if not ((target_type == "state.state" and target_port == "enter")
                        or (target_type == "state.branch" and target_port == "in")):
                    add("error", f"efw.json/links/{link_index}/to", "状态的 run 只能连接到 state.enter 或 branch.in", "把状态出口连接到下一个状态或分支的 in 端口")

        for branch in branch_nodes:
            branch_id = str(branch.get("id"))
            branch_input = incoming.get((branch_id, "in"), [])
            if len(branch_input) != 1:
                branch_index = component_index.get(branch_id)
                add("error", f"efw.json/components/{branch_index}", "每个状态分支必须且只能接收一个 state.run", "把一个状态的 run 连接到 branch.in")
            elif component_by_id[branch_input[0][1]].get("type") != "state.state" or branch_input[0][2] != "run":
                link_index = branch_input[0][0]
                add("error", f"efw.json/links/{link_index}/from", "branch.in 只能接收 state.state.run", "把分支输入连接到状态的 run 端口")

            branch_targets = {}
            for branch_port in ("true", "false"):
                routes = outgoing.get((branch_id, branch_port), [])
                if len(routes) > 1:
                    for link_index, *_ in routes[1:]:
                        add("error", f"efw.json/links/{link_index}/from", f"分支的 {branch_port} 出口只能有一个下游状态", "一个分支出口只能连接一个 state.enter")
                targets = set()
                for link_index, _, _, target_id, target_port in routes:
                    target_node = component_by_id[target_id]
                    if target_node.get("type") != "state.state" or target_port != "enter":
                        add("error", f"efw.json/links/{link_index}/to", "分支出口只能连接到同一状态机内的 state.enter", "把 true/false 出口连到下一个状态")
                    targets.add(target_id)
                branch_targets[branch_port] = targets
            same_target = branch_targets["true"] & branch_targets["false"]
            if same_target:
                branch_index = component_index.get(branch_id)
                target_names = "、".join(sorted(same_target))
                add("error", f"efw.json/components/{branch_index}", f"同一个分支的 true 和 false 不能汇入同一个状态：{target_names}", "删除其中一条路径，或让两个出口连接不同状态")

        for state in state_nodes:
            state_id = str(state.get("id"))
            for link_index, source_id, source_port, _, _ in incoming.get((state_id, "enter"), []):
                source_type = component_by_id[source_id].get("type")
                if not ((source_type == "state.state" and source_port == "run")
                        or (source_type == "state.branch" and source_port in {"true", "false"})):
                    add("error", f"efw.json/links/{link_index}/from", "state.enter 只能接收状态或分支的控制流", "从 state.run 或 branch.true/false 连接到 state.enter")

    # 函数绑定作用域：普通项目根蓝图绑定 src/、board/，导入项目绑定平台扫描根目录。
    platform_scan_roots = [item for item in _platform(model).get("scan_roots", []) if isinstance(item, str)]
    root_scopes = platform_scan_roots or ["src", "board"]
    function_props = {
        binding.get("property")
        for binding in (contract.get("function_binding") for contract in COMPONENTS.values())
        if isinstance(binding, dict) and isinstance(binding.get("property"), str)
    }
    for i, cnode in enumerate(components):
        if not isinstance(cnode, dict):
            continue
        parent = cnode.get("parent")
        parent_node = component_by_id.get(parent) if isinstance(parent, str) else None
        expected_scope = None
        if isinstance(parent_node, dict) and parent_node.get("type") == "module":
            expected_scope = str(parent_node.get("source_dir") or f"src/{parent}")
        props = cnode.get("props") if isinstance(cnode.get("props"), dict) else {}
        for prop in function_props:
            fn = props.get(prop)
            if not isinstance(fn, str) or not fn or fn not in (function_cards or {}):
                continue
            actual_scope = str(function_cards[fn].get("scope", ""))
            in_scope = (actual_scope == expected_scope or actual_scope.startswith(f"{expected_scope}/")) if expected_scope else any(
                actual_scope == scope or actual_scope.startswith(f"{scope}/") for scope in root_scopes
            )
            if not in_scope:
                scope_label = expected_scope or f"主蓝图的 {'、'.join(f'{scope}/' for scope in root_scopes)} 根目录"
                add("error", f"efw.json/components/{i}/props/{prop}", f"函数 {fn} 不属于当前蓝图作用域：{scope_label}", "选择当前模块目录中的函数，或把组件移回对应蓝图")

    seen_links: set[tuple[str, str]] = set()
    used_inputs: dict[str, str] = {}
    for i, lk in enumerate(links):
        base = f"efw.json/links/{i}"
        if not isinstance(lk, dict) or not isinstance(lk.get("from"), str) or not isinstance(lk.get("to"), str):
            add("error", base, "link 必须是含 from/to 的对象", '格式："from": "节点.端口", "to": "节点.端口"')
            continue
        src, dst = lk["from"], lk["to"]
        if (src, dst) in seen_links:
            add("error", base, f"重复连接：{src} → {dst}", "删除多余的一条")
            continue
        seen_links.add((src, dst))
        src_node, _, src_port = src.partition(".")
        dst_node, _, dst_port = dst.partition(".")
        if src_node not in component_ids or dst_node not in component_ids:
            add("error", base, f"连接引用了不存在的节点：{src if src_node not in component_ids else dst}", "检查节点 id 是否拼写正确")
            continue
        source_node = next(c for c in components if isinstance(c, dict) and c.get("id") == src_node)
        target_node = next(c for c in components if isinstance(c, dict) and c.get("id") == dst_node)
        out_specs = _node_ports(source_node, "outputs", function_cards, components)
        in_specs = _node_ports(target_node, "inputs", function_cards, components)
        out_ports = {p["name"]: p["channel"] for p in out_specs}
        in_ports = {p["name"]: p["channel"] for p in in_specs}
        if src_port not in out_ports:
            add("error", f"{base}/from", f"{src_node} 没有输出端口 {src_port!r}", f"可用的输出：{'、'.join(sorted(out_ports)) or '（无）'}")
            continue
        if dst_port not in in_ports:
            add("error", f"{base}/to", f"{dst_node} 没有输入端口 {dst_port!r}", f"可用的输入：{'、'.join(sorted(in_ports)) or '（无）'}")
            continue
        if out_ports[src_port] != in_ports[dst_port]:
            add("error", base, f"端口类型不匹配：{src} 是 {out_ports[src_port]}，{dst} 是 {in_ports[dst_port]}", "data 端口接 data，event 端口接 event")
            continue
        out_spec = next(p for p in out_specs if p["name"] == src_port)
        in_spec = next(p for p in in_specs if p["name"] == dst_port)
        if out_spec.get("value_type") == "unknown" or in_spec.get("value_type") == "unknown":
            add("error", base, "端口载荷类型未定义，不能连线", "把 C 类型或端口载荷类型改为 PortContract 支持的类型")
            continue
        if ((out_spec.get("channel") == "data" and out_spec.get("value_type") == "void")
                or (in_spec.get("channel") == "data" and in_spec.get("value_type") == "void")):
            add("error", base, "data 端口不能使用 void 载荷类型", "为数据端口绑定有返回值的函数")
            continue
        if out_spec.get("value_type") != in_spec.get("value_type"):
            add("error", base, f"载荷类型不匹配：{src} 是 {out_spec.get('value_type')}，{dst} 是 {in_spec.get('value_type')}", "显式增加转换组件，或让两端使用相同的 value_type")
            continue
        out_topic = out_spec.get("topic", "")
        in_topic = in_spec.get("topic", "")
        topic_boundary = {
            "event.topic",
        }
        source_is_boundary = node_types.get(src_node) in topic_boundary or (
            node_types.get(src_node) == "module" and src_port.startswith(("publish_", "subscribe_"))
        )
        target_is_boundary = node_types.get(dst_node) in topic_boundary or (
            node_types.get(dst_node) == "module" and dst_port.startswith(("publish_", "subscribe_"))
        )
        if source_is_boundary and target_is_boundary and out_topic != in_topic and (out_topic or in_topic):
            add("error", base, f"话题不匹配：{src} 是 {out_topic or '（未设置）'}，{dst} 是 {in_topic or '（未设置）'}", "让发布者、话题总线和订阅者使用同一个话题")
            continue
        if (node_types.get(src_node) == "module" or node_types.get(dst_node) == "module") and out_ports[src_port] in {"event", "data"}:
            module_control_port = (
                (node_types.get(src_node) == "module" and src_port.startswith("output_"))
                or (node_types.get(dst_node) == "module" and dst_port.startswith("input_"))
            )
            if (node_types.get(src_node) != "event.topic" and node_types.get(dst_node) != "event.topic"
                    and not (module_control_port and out_ports[src_port] == "event")):
                add("error", base, "模块通信端口必须经过 event.topic 话题总线", "在两个模块之间放置同名的 event.topic")
                continue
        state_types = {"state.state", "state.branch"}
        if node_types.get(src_node) in state_types and node_types.get(dst_node) in state_types \
                and state_group(source_node) != state_group(target_node):
            add("error", base, "不同状态组不能直接连线", "让两个节点使用相同的 machine 状态组名称，或通过普通事件组件通信")
            continue
        if parent_of.get(src_node) != parent_of.get(dst_node):
            add("error", base, "不能跨层级连线", "两个节点必须在同一个蓝图层级里（同一父模块）")
            continue
        target_is_state_enter = node_types.get(dst_node) == "state.state" and dst_port == "enter"
        if dst in used_inputs and not target_is_state_enter:
            add("error", base, f"输入端口 {dst} 已有来源（{used_inputs[dst]}）", "一个输入端口只能接一条线；先删除旧连线")
            continue
        used_inputs[dst] = src

    cards = function_cards or {}
    for index, cnode in enumerate(components):
        if not isinstance(cnode, dict):
            continue
        binding = _function_binding(str(cnode.get("type")))
        props = cnode.get("props") if isinstance(cnode.get("props"), dict) else {}
        function_name = props.get(binding.get("property")) if binding else None
        if not binding or not isinstance(function_name, str) or not function_name or function_name not in cards:
            continue
        for port in _node_ports(cnode, "inputs", cards, components):
            if port.get("channel") != "data" or port.get("value_type") == "void":
                continue
            ref = f"{cnode.get('id')}.{port.get('name')}"
            if ref not in used_inputs:
                add("error", f"efw.json/components/{index}/ports/{port.get('name')}", f"数据输入端口未连接：{port.get('name')}", "为该输入端口连接一个同类型的数据输出")

    for i, s in enumerate(signals):
        if isinstance(s, dict) and s.get("id") in signal_ids and s["id"] not in used_signals:
            add("warn", f"efw.json/signals/{i}", f"signal {s['id']} 未被任何 flow 使用", "接一个 step，或删除该 signal")

    return diags
