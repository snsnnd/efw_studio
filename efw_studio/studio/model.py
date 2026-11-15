"""efw.project.json 的读写、结构校验与原子落盘。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import errors as E
from .errors import StudioError, issue, pointer
from .ids import is_valid_id

SUPPORTED_SCHEMA = 1
DEFAULT_APP = "Core/Src/main.c"
DEFAULT_PLATFORM_INIT = "efw_platform_host_init"
DEFAULT_PLATFORM_HEADER = "efw/platform/host.h"
DEFAULT_GENERATED_DIR = "generated"
PROJECT_NAME = "efw.project.json"
TARGET_TOOLCHAIN = "arm-none-eabi"
TARGET_TOOLCHAINS = ("gcc", TARGET_TOOLCHAIN)

INT_FIELDS = ("flash_kb", "ram_kb")


class Project:
    def __init__(self, path: Path, data: dict):
        self.path = Path(path)
        self.data = data

    @property
    def root(self) -> Path:
        return self.path.parent

    @classmethod
    def load(cls, path: Path | None = None) -> "Project":
        target = Path(path) if path else Path.cwd() / PROJECT_NAME
        if not target.is_file():
            raise StudioError(
                E.SCHEMA_INVALID,
                f"找不到工程文件：{target.name}",
                hint="efw new --name <n> --target <mcu> --core cortex-m3 --flash 64 --ram 20",
                exit_code=E.EXIT_USAGE,
            )
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise StudioError(E.SCHEMA_INVALID, f"工程文件不是合法 JSON：{exc}", path=pointer())
        if not isinstance(data, dict):
            raise StudioError(E.SCHEMA_INVALID, "工程文件顶层必须是对象", path=pointer())
        return cls(target, data)

    def save(self) -> None:
        write_json_atomic(self.path, self.data)

    @property
    def components(self) -> list[dict]:
        return self.data.setdefault("components", [])

    @property
    def sources(self) -> dict:
        return self.data.setdefault("sources", {})

    @property
    def toolchain(self) -> str:
        target = self.data.get("target")
        if not isinstance(target, dict):
            return "gcc"
        value = target.get("toolchain", "gcc")
        return value if isinstance(value, str) else "gcc"

    def generated_dir(self) -> Path:
        return self.root / self.sources.get("generated_dir", DEFAULT_GENERATED_DIR)

    @property
    def in_place(self) -> bool:
        return self.data.get("in_place") is True

    @property
    def platform_init(self) -> str:
        value = self.sources.get("platform_init")
        return value if isinstance(value, str) and value else DEFAULT_PLATFORM_INIT

    @property
    def platform_header(self) -> str:
        value = self.sources.get("platform_header")
        return value if isinstance(value, str) and value else DEFAULT_PLATFORM_HEADER

    def app_path(self) -> Path:
        return self.root / self.sources.get("app", DEFAULT_APP)

    def component(self, component_id: str) -> tuple[int, dict] | None:
        for index, item in enumerate(self.components):
            if item.get("id") == component_id:
                return index, item
        return None

    def require_component(self, component_id: str) -> tuple[int, dict]:
        found = self.component(component_id)
        if found is None:
            raise StudioError(
                E.UNKNOWN_COMPONENT,
                f"工程中没有组件实例 {component_id}",
                path=pointer("components"),
                hint="efw ls",
            )
        return found

    def to_dict(self) -> dict:
        return json.loads(json.dumps(self.data))


def relative_posix(path: Path, base: Path) -> str:
    """相对 base 的 POSIX 路径；跨盘符无法相对化时退回绝对路径。"""
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:
        return Path(path).as_posix()


def write_json_atomic(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_name(path.name + ".efw.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def validate_structure(data: dict) -> list[dict]:
    """结构层校验：不依赖 catalog。"""
    found: list[dict] = []

    def add(code, path, message, hint=None):
        found.append(issue(code, path, message, hint))

    if not isinstance(data, dict):
        add(E.SCHEMA_INVALID, pointer(), "工程文件顶层必须是对象")
        return found

    schema = data.get("schema")
    if schema is None:
        add(E.SCHEMA_INVALID, pointer("schema"), "缺少 schema 字段")
    elif not isinstance(schema, int):
        add(E.SCHEMA_INVALID, pointer("schema"), "schema 必须是整数")
    elif schema != SUPPORTED_SCHEMA:
        add(E.SCHEMA_VERSION, pointer("schema"), f"schema={schema}，当前只支持 {SUPPORTED_SCHEMA}")

    efw = data.get("efw")
    if not isinstance(efw, dict):
        add(E.SCHEMA_INVALID, pointer("efw"), "缺少 efw 对象")
    elif not isinstance(efw.get("path"), str) or not efw.get("path"):
        add(E.SCHEMA_INVALID, pointer("efw", "path"), "efw.path 必须是非空字符串")

    target = data.get("target")
    if not isinstance(target, dict):
        add(E.SCHEMA_INVALID, pointer("target"), "缺少 target 对象")
    else:
        for key in ("mcu", "core"):
            if not isinstance(target.get(key), str) or not target.get(key):
                add(E.SCHEMA_INVALID, pointer("target", key), f"target.{key} 必须是非空字符串")
        for key in INT_FIELDS:
            value = target.get(key)
            if not isinstance(value, int) or isinstance(value, bool):
                add(E.SCHEMA_INVALID, pointer("target", key), f"target.{key} 必须是整数")
        toolchain = target.get("toolchain", "gcc")
        if not isinstance(toolchain, str) or toolchain not in TARGET_TOOLCHAINS:
            add(
                E.TARGET_UNSUPPORTED,
                pointer("target", "toolchain"),
                f"未知工具链 {toolchain!r}",
                "支持 gcc（宿主验证构建）与 arm-none-eabi（裸机目标构建）",
            )

    sources = data.get("sources")
    if sources is not None:
        if not isinstance(sources, dict):
            add(E.SCHEMA_INVALID, pointer("sources"), "sources 必须是对象")
        else:
            for key in ("app", "generated_dir"):
                value = sources.get(key)
                if value is not None and not isinstance(value, str):
                    add(E.SCHEMA_INVALID, pointer("sources", key), f"sources.{key} 必须是字符串")
            dirs = sources.get("include_dirs")
            if dirs is not None and (not isinstance(dirs, list) or not all(isinstance(x, str) for x in dirs)):
                add(E.SCHEMA_INVALID, pointer("sources", "include_dirs"), "include_dirs 必须是字符串数组")

    modules = data.get("modules")
    if modules is not None:
        if not isinstance(modules, dict):
            add(E.SCHEMA_INVALID, pointer("modules"), "modules 必须是对象")
        else:
            for key, value in modules.items():
                if not isinstance(value, bool):
                    add(E.SCHEMA_INVALID, pointer("modules", key), f"modules.{key} 必须是布尔值")

    capacity = data.get("capacity")
    if capacity is not None:
        if not isinstance(capacity, dict):
            add(E.SCHEMA_INVALID, pointer("capacity"), "capacity 必须是对象")
        else:
            for key, value in capacity.items():
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    add(E.SCHEMA_INVALID, pointer("capacity", key), f"capacity.{key} 必须是非负整数")

    in_place = data.get("in_place")
    if in_place is not None and not isinstance(in_place, bool):
        add(E.SCHEMA_INVALID, pointer("in_place"), "in_place 必须是布尔值")

    components = data.get("components", [])
    if not isinstance(components, list):
        add(E.SCHEMA_INVALID, pointer("components"), "components 必须是数组")
        return found

    seen: dict[str, int] = {}
    for index, item in enumerate(components):
        base = pointer("components", index)
        if not isinstance(item, dict):
            add(E.SCHEMA_INVALID, base, "组件实例必须是对象")
            continue
        component_id = item.get("id")
        if not isinstance(component_id, str):
            add(E.SCHEMA_INVALID, base + pointer("id"), "缺少 id")
        elif not is_valid_id(component_id):
            add(E.BAD_ID, base + pointer("id"), f"id {component_id!r} 不符合 [a-z][a-z0-9_]*")
        elif component_id in seen:
            add(E.DUPLICATE_ID, base + pointer("id"), f"id {component_id!r} 与 /components/{seen[component_id]} 重复")
        else:
            seen[component_id] = index

        if not isinstance(item.get("type"), str):
            add(E.SCHEMA_INVALID, base + pointer("type"), "缺少 type")

        params = item.get("params")
        if params is not None and not isinstance(params, dict):
            add(E.SCHEMA_INVALID, base + pointer("params"), "params 必须是对象")

        io = item.get("io")
        if io is not None:
            if not isinstance(io, dict):
                add(E.SCHEMA_INVALID, base + pointer("io"), "io 必须是对象")
            else:
                if io.get("main") is not None and not isinstance(io.get("main"), str):
                    add(E.SCHEMA_INVALID, base + pointer("io", "main"), "io.main 必须是字符串")
                extra = io.get("extra")
                if extra is not None and (not isinstance(extra, list) or not all(isinstance(x, str) for x in extra)):
                    add(E.SCHEMA_INVALID, base + pointer("io", "extra"), "io.extra 必须是字符串数组")

        impl = item.get("impl")
        if impl is not None and not isinstance(impl, dict):
            add(E.SCHEMA_INVALID, base + pointer("impl"), "impl 必须是对象")

    return found


def flatten_changes(before, after, prefix: str = "") -> list[dict]:
    """把前后差异摊平成 {(op, path, value)} 列表，供 --dry-run 与变更摘要。"""
    changes: list[dict] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            path = prefix + pointer(key)
            if key not in before:
                changes.append({"op": "add", "path": path, "value": after[key]})
            elif key not in after:
                changes.append({"op": "remove", "path": path})
            else:
                changes.extend(flatten_changes(before[key], after[key], path))
        return changes
    if isinstance(before, list) and isinstance(after, list):
        if before != after:
            changes.append({"op": "replace", "path": prefix or pointer(), "value": after})
        return changes
    if before != after:
        changes.append({"op": "replace", "path": prefix or pointer(), "value": after})
    return changes
