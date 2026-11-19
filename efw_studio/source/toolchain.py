"""可信工具链源码索引（§23.2、M3.5-d）。

边界：
- 只有编译器的 ``-fsyntax-only -aux-info`` 成功时，函数事实才标记 verified。
- 工具链缺失或单个 TU 失败时由调用方降级为 discovery，不在这里伪造事实。
- 不写工程文件；aux 输出走临时文件或 ``/dev/stdout``。
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from efw_studio.c_parser import scan_source
from efw_studio.source.snapshot import FieldFact, FunctionFact, RecordFact

_STORAGE = re.compile(r"^(?:extern|static|inline|__inline__|__inline|register)\b\s*")
_QUALIFIER = re.compile(r"^(?:const|volatile|restrict|_Noreturn|__NO_RETURN)\s+")
_AUX = re.compile(r"^/\* (?P<path>.+):(?P<line>\d+):(?P<marker>[A-Za-z]+) \*/ (?P<decl>.+)$")
_CALL = re.compile(r"^(?P<ret>.+?)\b(?P<name>[A-Za-z_]\w*)\s*\((?P<params>.*)\)\s*;?$")
_TRAILING_COMMENT = re.compile(r"\s*/\*.*\*/\s*$")
_COMBINING = {
    "void", "char", "short", "int", "long", "float", "double",
    "signed", "unsigned", "const", "volatile", "struct", "union", "enum",
    "_Bool", "bool", "restrict",
}


@dataclass(frozen=True)
class BuildContext:
    """声明层面的有效构建上下文；不包含探测到的工具链版本。"""

    compiler_id: str = ""
    defines: tuple[tuple[str, str], ...] = ()
    include_roots: tuple[str, ...] = ()
    target_args: tuple[str, ...] = ()
    language: str = "c11"

    def as_dict(self) -> dict[str, object]:
        return {
            "compiler_id": self.compiler_id,
            "defines": [f"{name}={value}" for name, value in self.defines],
            "include_roots": list(self.include_roots),
            "target_args": list(self.target_args),
            "language": self.language,
        }

    def define_args(self) -> tuple[str, ...]:
        return tuple(f"-D{name}={value}" if value else f"-D{name}" for name, value in self.defines)

    def include_args(self) -> tuple[str, ...]:
        return tuple(f"-I{root}" for root in self.include_roots)


@dataclass(frozen=True)
class Toolchain:
    argv: tuple[str, ...]
    compiler_id: str
    via_wsl: bool = False


@dataclass(frozen=True)
class UnitIndex:
    facts: tuple[FunctionFact, ...] = ()
    ok: bool = False
    reason: str = ""
    detail: str = ""


def detect_toolchain() -> Toolchain | None:
    """按 EFW_CC → arm-none-eabi-gcc → gcc 顺序探测；Windows 上回退 WSL。"""
    override = os.environ.get("EFW_CC", "").strip()
    if override:
        try:
            argv = tuple(shlex.split(override))
        except ValueError:
            argv = ()
        if argv:
            tool = _native_or_wsl(argv)
            if tool is not None:
                return tool
    for name in ("arm-none-eabi-gcc", "gcc"):
        found = shutil.which(name)
        if found:
            return Toolchain(argv=(name,), compiler_id=name)
    if os.name == "nt":
        for name in ("arm-none-eabi-gcc", "gcc"):
            if _probe(("wsl", "-e", name)):
                return Toolchain(argv=("wsl", "-e", name), compiler_id=name, via_wsl=True)
    return None


def _native_or_wsl(argv: tuple[str, ...]) -> Toolchain | None:
    if argv[0] == "wsl":
        return Toolchain(argv=argv, compiler_id=argv[-1], via_wsl=True)
    if shutil.which(argv[0]):
        return Toolchain(argv=argv, compiler_id=Path(argv[0]).name)
    if os.name == "nt" and _probe(("wsl", "-e", *argv)):
        return Toolchain(argv=("wsl", "-e", *argv), compiler_id=Path(argv[0]).name, via_wsl=True)
    return None


def _probe(argv: Sequence[str]) -> bool:
    try:
        result = subprocess.run(
            [*argv, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def read_keil_build(project_root: Path, project_file: str) -> BuildContext | None:
    """读取 Keil uvprojx 的首个 Target 的宏与 include 路径。"""
    if not project_file:
        return None
    target = (project_root / project_file).resolve()
    if not target.is_file():
        return None
    try:
        tree = ET.parse(target)
    except (ET.ParseError, OSError):
        return None
    root = tree.getroot()
    node = root.find(".//Target")
    if node is None:
        return None
    defines = _keil_defines(_find_text(node, ".//Cads/VariousControls/Define"))
    includes = _keil_includes(
        _find_text(node, ".//Cads/VariousControls/IncludePath"),
        target.parent,
    )
    cpu = _find_text(node, ".//AdsCpuType").strip().strip('"')
    if not cpu:
        match = re.search(r'CPUTYPE\("([^"]+)"\)', _find_text(node, ".//Cpu"))
        cpu = match.group(1) if match else ""
    return BuildContext(
        compiler_id="keil",
        defines=defines,
        include_roots=includes,
        target_args=_target_args(cpu),
    )


_CPU_ARGS = {
    "cortex-m0": ("-mcpu=cortex-m0", "-mthumb"),
    "cortex-m0+": ("-mcpu=cortex-m0plus", "-mthumb"),
    "cortex-m0plus": ("-mcpu=cortex-m0plus", "-mthumb"),
    "cortex-m1": ("-mcpu=cortex-m1", "-mthumb"),
    "cortex-m3": ("-mcpu=cortex-m3", "-mthumb"),
    "cortex-m4": ("-mcpu=cortex-m4", "-mthumb"),
    "cortex-m7": ("-mcpu=cortex-m7", "-mthumb"),
    "cortex-m23": ("-mcpu=cortex-m23", "-mthumb"),
    "cortex-m33": ("-mcpu=cortex-m33", "-mthumb"),
}


def _target_args(cpu: str) -> tuple[str, ...]:
    return _CPU_ARGS.get(cpu.strip().lower(), ())


def _find_text(node: ET.Element, path: str) -> str:
    found = node.find(path)
    return (found.text or "") if found is not None else ""


def _keil_defines(text: str) -> tuple[tuple[str, str], ...]:
    values: list[tuple[str, str]] = []
    for raw in text.replace("\n", ",").split(","):
        item = raw.strip()
        if not item:
            continue
        name, sep, value = item.partition("=")
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        values.append((name, value.strip() if sep else "1"))
    return tuple(values)


def _keil_includes(text: str, base: Path) -> tuple[str, ...]:
    values: list[str] = []
    for raw in text.replace("\n", ";").split(";"):
        item = raw.strip().replace("\\", "/")
        if not item:
            continue
        path = Path(item)
        if not path.is_absolute():
            path = base / path
        values.append(str(path.resolve()))
    return tuple(dict.fromkeys(values))


def build_context(
    model: Mapping[str, object],
    project_root: Path,
    extra_defines: Iterable[tuple[str, str]] = (),
) -> BuildContext:
    """合并 v2 build、v1 Keil 工程、platform include roots 与显式宏。"""
    platform = model.get("platform")
    platform = platform if isinstance(platform, Mapping) else {}
    build = model.get("build")
    build = build if isinstance(build, Mapping) else {}

    keil = None
    if platform.get("keil_project"):
        keil = read_keil_build(project_root, str(platform["keil_project"]))
    defines: dict[str, str] = {}
    if keil is not None:
        for name, value in keil.defines:
            defines[name] = value
    raw_defines = build.get("defines")
    if isinstance(raw_defines, Mapping):
        for name, value in raw_defines.items():
            defines[str(name)] = "" if value is None else str(value)
    for name, value in extra_defines:
        defines[str(name)] = str(value)

    roots: list[str] = []
    for raw in platform.get("include_roots") or ():
        roots.append(str(raw))
    for raw in build.get("extra_include_roots") or ():
        roots.append(str(raw))
    if keil is not None:
        roots.extend(keil.include_roots)

    compiler_id = str(build.get("compiler_id") or ("keil" if platform.get("keil_project") else ""))
    return BuildContext(
        compiler_id=compiler_id,
        defines=tuple(defines.items()),
        include_roots=tuple(dict.fromkeys(roots)),
        target_args=keil.target_args if keil is not None else (),
    )


def index_unit(
    project_root: Path,
    relative: str,
    context: BuildContext,
    toolchain: Toolchain,
    *,
    known_paths: Iterable[str] = (),
    timeout: float = 20.0,
) -> UnitIndex:
    """编译单个 TU 并解析 aux-info；失败时不产生 verified 事实。"""
    return _run_aux(
        project_root,
        context,
        toolchain,
        source_args=(relative,),
        input_text=None,
        known_paths=known_paths,
        timeout=timeout,
        label=relative,
    )


def index_header_unit(
    project_root: Path,
    relative: str,
    context: BuildContext,
    toolchain: Toolchain,
    *,
    known_paths: Iterable[str] = (),
    timeout: float = 20.0,
) -> UnitIndex:
    """把项目头文件当作独立 TU 编译，取得 ``static inline`` 函数事实。

    模型引用的头文件不一定被任何 ``.c`` 包含；用 stdin 构造一个只 include
    该头文件的探针 TU，仍由同一工具链与构建上下文完成语义检查。
    """
    return _run_aux(
        project_root,
        context,
        toolchain,
        source_args=("-x", "c", "-"),
        input_text=f'#include "{relative}"\n',
        known_paths=known_paths,
        timeout=timeout,
        label=f"header:{relative}",
    )


def _run_aux(
    project_root: Path,
    context: BuildContext,
    toolchain: Toolchain,
    *,
    source_args: tuple[str, ...],
    input_text: str | None,
    known_paths: Iterable[str],
    timeout: float,
    label: str,
) -> UnitIndex:
    argv = list(toolchain.argv)
    argv.append(f"-std={context.language or 'c11'}")
    argv.extend(context.target_args)
    argv.extend(context.define_args())
    argv.extend(_toolchain_includes(context, toolchain))
    descriptor, aux_path = tempfile.mkstemp(prefix="efw_aux_", suffix=".txt")
    os.close(descriptor)
    aux_target = _wsl_path(aux_path) if toolchain.via_wsl else aux_path
    argv.extend(["-fsyntax-only", "-aux-info", aux_target, *source_args])

    try:
        # input=None 不会重定向 stdin，子进程会继承服务自己的 stdin 并可能吞掉 RPC 行。
        stdin = {"input": input_text} if input_text is not None else {"stdin": subprocess.DEVNULL}
        result = subprocess.run(
            argv,
            cwd=str(project_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            **stdin,
        )
    except subprocess.TimeoutExpired:
        return UnitIndex(ok=False, reason="toolchain-timeout", detail=f"编译超时：{label}")
    except OSError as exc:
        return UnitIndex(ok=False, reason="toolchain-unavailable", detail=str(exc))

    try:
        aux_text = Path(aux_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        aux_text = result.stdout
    finally:
        Path(aux_path).unlink(missing_ok=True)

    if result.returncode != 0:
        detail = next((line.strip() for line in result.stderr.splitlines() if line.strip()), "")
        return UnitIndex(ok=False, reason="toolchain-compile-error", detail=detail or f"退出码 {result.returncode}")

    paths = set(known_paths)
    return UnitIndex(
        facts=parse_aux_info(aux_text, paths),
        ok=True,
    )


def _toolchain_includes(context: BuildContext, toolchain: Toolchain) -> tuple[str, ...]:
    if not toolchain.via_wsl:
        return context.include_args()
    return tuple(f"-I{_wsl_path(root)}" for root in context.include_roots)


def _wsl_path(value: str) -> str:
    """把 Windows 绝对路径转换为 WSL 的 /mnt/<drive>/... 形式。"""
    path = value.replace("\\", "/")
    match = re.match(r"^([A-Za-z]):/(.*)$", path)
    if not match:
        return path
    return f"/mnt/{match.group(1).lower()}/{match.group(2)}"


def parse_aux_info(text: str, known_paths: Iterable[str]) -> tuple[FunctionFact, ...]:
    """解析 GCC ``-aux-info`` 输出；只保留项目内文件的事实。"""
    known = {path.replace("\\", "/") for path in known_paths}
    facts: list[FunctionFact] = []
    for raw in text.splitlines():
        match = _AUX.match(raw.strip())
        if not match:
            continue
        marker = match.group("marker")
        if "C" not in marker and "F" not in marker:
            continue
        path = _match_known(match.group("path"), known)
        if path is None:
            continue
        decl = _TRAILING_COMMENT.sub("", match.group("decl")).strip()
        call = _CALL.match(decl)
        if not call or "(" in call.group("ret"):
            continue
        ret = _clean_type(call.group("ret"))
        if not ret:
            continue
        params = _params(call.group("params"))
        facts.append(
            FunctionFact(
                name=call.group("name"),
                path=path,
                line=int(match.group("line")),
                return_type=ret,
                params=params,
                confidence="verified",
                definition="F" in marker,
            )
        )
    return tuple(facts)


def _match_known(value: str, known: set[str]) -> str | None:
    normalized = value.replace("\\", "/")
    if normalized in known:
        return normalized
    matches = [path for path in known if normalized.endswith("/" + path)]
    return matches[0] if len(matches) == 1 else None


def _clean_type(value: str) -> str:
    text = _normalise_type(value)
    while True:
        updated = _STORAGE.sub("", text).strip()
        if updated == text:
            break
        text = updated
    text = _normalise_type(text)
    if "*" not in text:
        # 返回值上的顶层限定符不影响 C 函数类型；常见于 __NO_RETURN 宏。
        while True:
            updated = _QUALIFIER.sub("", text).strip()
            if updated == text or not updated:
                break
            text = updated
    return _normalise_type(text)


def _normalise_type(value: str) -> str:
    return re.sub(r"\s*\*\s*", "*", re.sub(r"\s+", " ", value.strip()))


def _params(text: str) -> tuple[str, ...]:
    items = _split_top_level(text)
    if len(items) == 1 and _normalise_type(items[0]) in {"", "void"}:
        return ()
    params: list[str] = []
    for item in items:
        value = _strip_name(item)
        if value:
            params.append(value)
    return tuple(params)


def _split_top_level(text: str) -> list[str]:
    items: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            items.append(text[start:index].strip())
            start = index + 1
    items.append(text[start:].strip())
    return [item for item in items if item]


def _strip_name(param: str) -> str:
    value = param.strip()
    if not value:
        return ""
    if "(" in value:
        # 函数指针参数不在这里猜测，原样保留。
        return _normalise_type(value)
    match = re.match(r"^(.*?)([A-Za-z_]\w*)(\s*\[[^\]]*\])?$", value)
    if not match:
        return _normalise_type(value)
    head = (match.group(1) or "").strip()
    name = match.group(2)
    array = (match.group(3) or "").strip()
    if not head or name in _COMBINING:
        return _normalise_type(value)
    return _normalise_type(f"{head} {array}".strip())


def referenced_record_headers(
    model: Mapping[str, object], files: Iterable[object]
) -> tuple[tuple[str, str], ...]:
    """模型显式引用的记录头文件（types[].header、context.header）。"""
    by_path = {str(getattr(item, "path", "")): item for item in files}
    values: list[str] = []
    for entry in model.get("types") or ():
        if isinstance(entry, Mapping) and isinstance(entry.get("header"), str):
            values.append(entry["header"])
    for component in model.get("components") or ():
        if not isinstance(component, Mapping):
            continue
        context = component.get("context")
        if isinstance(context, Mapping) and isinstance(context.get("header"), str):
            values.append(context["header"])
        props = component.get("props")
        if isinstance(props, Mapping) and isinstance(props.get("payload_c_header"), str):
            # v1 topic 载荷头文件：其转换钩子可能只在该头文件中定义。
            values.append(props["payload_c_header"])
    result: list[tuple[str, str]] = []
    for value in dict.fromkeys(values):
        path = _resolve_header(value, by_path)
        if path is not None:
            result.append((path, str(getattr(by_path[path], "content", ""))))
    return tuple(result)


def _resolve_header(value: str, by_path: Mapping[str, object]) -> str | None:
    normalized = value.replace("\\", "/")
    if normalized in by_path:
        return normalized
    matches = [path for path in by_path if path.endswith("/" + normalized)]
    return matches[0] if len(matches) == 1 else None


def collect_record_facts(    project_root: Path,
    headers: Iterable[tuple[str, str]],
    context: BuildContext,
    toolchain: Toolchain | None,
    *,
    timeout: float = 20.0,
) -> tuple[RecordFact, ...]:
    """从项目头文件提取 struct/union 字段；只有预处理+解析成功才是 verified。"""
    records: list[RecordFact] = []
    for path, content in headers:
        scanned: dict | None = None
        confidence = "verified"
        if toolchain is not None:
            scanned = _scan_preprocessed_header(project_root, path, context, toolchain, timeout)
        if not isinstance(scanned, dict):
            scanned = scan_source(content)
            confidence = "discovery"
        if not isinstance(scanned, dict):
            continue
        for record in scanned.get("types", ()):
            fields = tuple(
                FieldFact(
                    name=str(field["name"]),
                    type=str(field["type"]),
                    value_type=str(field["value_type"]),
                )
                for field in record.get("fields", ())
            )
            if not fields:
                continue
            records.append(
                RecordFact(
                    name=str(record["name"]),
                    kind=str(record.get("kind", "struct")),
                    path=path,
                    line=int(record.get("line", 1)),
                    fields=fields,
                    confidence=confidence,
                )
            )
    return tuple(records)


def _scan_preprocessed_header(
    project_root: Path,
    relative: str,
    context: BuildContext,
    toolchain: Toolchain,
    timeout: float,
) -> dict | None:
    argv = list(toolchain.argv)
    argv.append(f"-std={context.language or 'c11'}")
    argv.extend(context.target_args)
    argv.extend(context.define_args())
    argv.extend(_toolchain_includes(context, toolchain))
    argv.extend(["-E", "-P", relative])
    try:
        result = subprocess.run(
            argv,
            cwd=str(project_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return scan_source(result.stdout)
