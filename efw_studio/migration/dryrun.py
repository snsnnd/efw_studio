"""v1 → v2 迁移预检（dry-run，§12）。

转换口径：
- `x/y` 移到 layout.json；组件/连线的执行语义进入 efw.json。
- 字符串端点 `a.b` 解析为对象，按端点与边种类生成稳定 link ID。
- 旧函数属性（read_fn/run_fn/write_fn）转换为显式 bindings.run，参数按旧契约
  data 输入顺序对应真实 C 参数位置；context 参数必须显式声明，否则阻断。
- 旧 topic 名映射为单一 event.topic + topic_ref；record 载荷进入 types[]，旧
  payload_publish_fn/payload_subscribe_fn 映射为 topic hooks，context 必须显式提供。
- 根层可执行节点在无模块时包装为一个 module；已有模块时出现孤儿节点则阻断。
- 非空 flows/signals/events/machines 逐项阻断，不直接删除。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.api import (
    COMPILER_VERSION,
    EFW0600,
    CompileOptions,
    Diagnostic,
    DiagnosticLocation,
    ProjectSnapshot,
    has_error,
    sort_diagnostics,
)
from efw_studio.compiler.canonical import digest
from efw_studio.compiler.pipeline import check_project
from efw_studio.compiler.registry import ResolvedRegistry, load_registry
from efw_studio.compiler.schema import validate_model
from efw_studio.source.c_provider import collect_facts, collect_header_facts
from efw_studio.source.snapshot import build_index, read_source_files
from efw_studio.source.toolchain import (
    build_context,
    collect_record_facts,
    detect_toolchain,
    referenced_record_headers,
)

REPO = Path(__file__).resolve().parents[2]
V1_REGISTRY_PATH = REPO / "component_registry.json"
MIGRATION_VERSION = 1
MODEL_FILE = "efw.json"

V2_TOP_LEVEL = frozenset(
    {"version", "name", "tick_ms", "platform", "build", "components", "links", "slots", "types", "extensions"}
)
LEGACY_FIELDS = ("flows", "signals", "events", "machines")
STATE_TYPES = frozenset({"state.state", "state.branch"})
ROOT_TYPES = frozenset({"module", "event.topic"})
DECLARABLE_ADAPTERS = frozenset(
    {"system.action", "sensor.custom", "processor.custom", "actuator.custom"}
)
SCALAR_C = {
    "bool": ("bool", "_Bool"),
    "i8": ("int8_t",),
    "u8": ("uint8_t",),
    "i16": ("int16_t",),
    "u16": ("uint16_t",),
    "i32": ("int32_t", "int"),
    "u32": ("uint32_t", "unsigned int"),
    "f32": ("float",),
}
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class MigrationInputError(ValueError):
    """工程或注册表无法读取，调用方应返回输入错误而不是迁移 blocker。"""


@dataclass(frozen=True)
class MigrationReport:
    project: Path
    source_version: int | None
    changed: bool
    ready: bool
    token: str
    candidate: Mapping[str, object] | None
    layout: Mapping[str, object] | None
    diagnostics: tuple[Diagnostic, ...]
    counts: Mapping[str, int]
    check_ok: bool | None = None

    @property
    def blockers(self) -> tuple[Diagnostic, ...]:
        return tuple(item for item in self.diagnostics if item.level == "error")

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        return tuple(item for item in self.diagnostics if item.level == "warn")

    def as_dict(self) -> dict:
        return {
            "project": self.project.as_posix(),
            "source_version": self.source_version,
            "changed": self.changed,
            "ready": self.ready,
            "token": self.token,
            "counts": dict(self.counts),
            "check_ok": self.check_ok,
            "candidate": self.candidate,
            "layout": self.layout,
            "diagnostics": [_diagnostic_dict(item) for item in self.diagnostics],
        }


def _diagnostic_dict(item: Diagnostic) -> dict:
    return {
        "id": item.id,
        "code": item.code,
        "level": item.level,
        "phase": item.phase,
        "reason": item.reason,
        "message": item.message,
        "hint": item.hint,
        "file": item.location.file,
        "json_pointer": item.location.json_pointer,
        "node_id": item.location.node_id,
        "link_id": item.location.link_id,
    }


def _assemble_token(
    model: object,
    files: tuple,
    v1_registry: object,
    v2_registry: ResolvedRegistry,
    context: Mapping[str, object] | None,
    build: object,
    toolchain_id: str,
) -> str:
    return digest(
        {
            "migration": MIGRATION_VERSION,
            "model": model,
            "sources": [{"path": item.path, "sha256": item.sha256} for item in files],
            "v1_registry": v1_registry,
            "v2_registry": v2_registry.hash,
            "context": dict(context) if isinstance(context, Mapping) else None,
            "build": build.as_dict() if hasattr(build, "as_dict") else build,
            "toolchain": toolchain_id,
            "compiler": COMPILER_VERSION,
        }
    )


def plan_migration(
    project: Path,
    registry_path: Path | None = None,
    context: Mapping[str, object] | None = None,
    *,
    defines: tuple[tuple[str, str], ...] = (),
) -> MigrationReport:
    """对单个工程做 v1 → v2 预检；不写任何文件。"""
    root = _project_root(project)
    model_path = root / MODEL_FILE
    try:
        model = json.loads(model_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise MigrationInputError(f"缺少 {MODEL_FILE}：{root}") from error
    except json.JSONDecodeError as error:
        raise MigrationInputError(f"{MODEL_FILE} 不是合法 JSON：{error}") from error
    if not isinstance(model, dict):
        raise MigrationInputError(f"{MODEL_FILE} 顶层必须是对象")

    v2_registry, registry_diagnostics = load_registry()
    v1_path = registry_path or V1_REGISTRY_PATH
    try:
        v1_registry = json.loads(v1_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise MigrationInputError(f"无法读取 v1 注册表 {v1_path}：{error}") from error
    if not isinstance(v1_registry, dict):
        raise MigrationInputError(f"v1 注册表 {v1_path} 顶层必须是对象")

    files, source_diagnostics = read_source_files(root, _source_paths(root, model))
    build = build_context(model, root, defines)
    toolchain = detect_toolchain()
    base_facts, index_warnings = collect_facts(files, build, root, toolchain)
    known_paths = {item.path for item in files}
    build_hash = digest(
        [
            *[{"path": item.path, "sha256": item.sha256} for item in files],
            {"build": build.as_dict()},
            {"toolchain": toolchain.compiler_id if toolchain is not None else ""},
        ]
    )
    headers = referenced_record_headers(model, files)
    header_facts, header_warnings = collect_header_facts(
        headers, build, root, toolchain, known_paths=known_paths
    )
    records = collect_record_facts(root, headers, build, toolchain)
    index = build_index(files, (*base_facts, *header_facts), build_hash, records)
    token = _assemble_token(
        model,
        files,
        v1_registry,
        v2_registry,
        context,
        build,
        toolchain.compiler_id if toolchain is not None else "",
    )
    version = model.get("version")
    counts = {"components_in": 0, "components_out": 0, "links_in": 0, "links_out": 0, "types": 0}

    if version == 2:
        diagnostics = tuple(
            sort_diagnostics(
                list(validate_model(model))
                + list(registry_diagnostics)
                + list(index_warnings)
                + list(header_warnings)
                + list(index.diagnostics)
            )
        )
        return MigrationReport(
            project=root,
            source_version=2,
            changed=False,
            ready=not has_error(diagnostics),
            token=token,
            candidate=None,
            layout=None,
            diagnostics=diagnostics,
            counts=counts,
        )

    if version != 1:
        diagnostics = (
            _blocker(
                "unsupported-version",
                f"不支持的模型版本：{version!r}",
                "迁移只接受 version 1；已是 version 2 时返回 changed=false",
                pointer="/version",
            ),
        )
        return MigrationReport(
            project=root,
            source_version=version if isinstance(version, int) else None,
            changed=False,
            ready=False,
            token=token,
            candidate=None,
            layout=None,
            diagnostics=diagnostics,
            counts=counts,
        )

    converter = _Converter(root, model, v1_registry, v2_registry, index, context)
    candidate, layout = converter.run()
    headers = referenced_record_headers(candidate, files)
    header_facts, header_warnings = collect_header_facts(
        headers, build, root, toolchain, known_paths=known_paths
    )
    records = collect_record_facts(root, headers, build, toolchain)
    index = build_index(files, (*base_facts, *header_facts), build_hash, records)
    diagnostics = (
        list(converter.diagnostics)
        + list(source_diagnostics)
        + list(index_warnings)
        + list(header_warnings)
        + list(index.diagnostics)
        + list(registry_diagnostics)
    )
    counts = {
        "components_in": len(converter.original_components),
        "components_out": len(candidate["components"]),
        "links_in": len(converter.original_links),
        "links_out": len(candidate["links"]),
        "types": len(candidate.get("types", [])),
    }

    # 已有迁移 blocker 时候选模型必然是残缺的，schema 的必填报错不再重复刷屏；
    # 修复 blocker 后仍需通过 schema 与完整 check 才算就绪。
    if not has_error(tuple(diagnostics)):
        diagnostics.extend(validate_model(candidate))
    ordered = sort_diagnostics(diagnostics)
    ready = not has_error(tuple(ordered))
    check_ok: bool | None = None
    if ready:
        snapshot = ProjectSnapshot(
            model=candidate,
            model_revision="migration-dry-run",
            sources=files,
            source_index=index,
            profile=candidate.get("platform"),
            registry=v2_registry,
        )
        check = check_project(snapshot, CompileOptions())
        check_ok = check.ok
        ordered = sort_diagnostics(list(ordered) + list(check.diagnostics))
        ready = not has_error(tuple(ordered))

    return MigrationReport(
        project=root,
        source_version=1,
        changed=True,
        ready=ready,
        token=token,
        candidate=candidate,
        layout=layout,
        diagnostics=tuple(ordered),
        counts=counts,
        check_ok=check_ok,
    )


def _project_root(project: Path) -> Path:
    root = Path(project).expanduser().resolve()
    if root.is_file() and root.name == MODEL_FILE:
        root = root.parent
    return root


def _blocker(
    reason: str,
    message: str,
    hint: str,
    *,
    pointer: str | None = None,
    node_id: str | None = None,
    link_id: str | None = None,
) -> Diagnostic:
    subject = f"component:{node_id}" if node_id else (f"link:{link_id}" if link_id else f"pointer:{pointer or '/'}")
    return Diagnostic(
        code=EFW0600,
        level="error",
        phase="migrate",
        message=message,
        hint=hint,
        location=DiagnosticLocation(
            file=MODEL_FILE, json_pointer=pointer, node_id=node_id, link_id=link_id
        ),
        subject=subject,
        reason=reason,
    )


def _warning(
    reason: str,
    message: str,
    hint: str,
    *,
    pointer: str | None = None,
    node_id: str | None = None,
) -> Diagnostic:
    subject = f"component:{node_id}" if node_id else f"pointer:{pointer or '/'}"
    return Diagnostic(
        code=EFW0600,
        level="warn",
        phase="migrate",
        message=message,
        hint=hint,
        location=DiagnosticLocation(file=MODEL_FILE, json_pointer=pointer, node_id=node_id),
        subject=subject,
        reason=reason,
    )


def _source_paths(root: Path, model: Mapping[str, object]) -> list[str]:
    platform = model.get("platform")
    platform = platform if isinstance(platform, Mapping) else {}
    roots = [item for item in platform.get("scan_roots") or () if isinstance(item, str)]
    if not roots:
        roots = ["src", "board"]
    paths: set[str] = set()
    for relative in roots:
        directory = root / relative
        if not directory.is_dir():
            continue
        for item in directory.rglob("*"):
            if not item.is_file() or item.suffix not in {".c", ".h"}:
                continue
            if any(part.startswith(".") for part in item.relative_to(root).parts):
                continue
            paths.add(item.relative_to(root).as_posix())
    for component in model.get("components") or ():
        if not isinstance(component, Mapping) or component.get("type") != "module":
            continue
        source_dir = component.get("source_dir")
        if not isinstance(source_dir, str):
            continue
        directory = root / source_dir
        if not directory.is_dir():
            continue
        for item in directory.rglob("*"):
            if item.is_file() and item.suffix in {".c", ".h"}:
                paths.add(item.relative_to(root).as_posix())
    return sorted(paths)


class _Converter:
    def __init__(
        self,
        root: Path,
        model: Mapping[str, object],
        v1_registry: Mapping[str, object],
        v2_registry: ResolvedRegistry,
        index,
        context: Mapping[str, object] | None = None,
    ):
        self.root = root
        self.model = model
        self.context = dict(context) if isinstance(context, Mapping) else None
        self.v1_components = v1_registry.get("components")
        self.v1_components = self.v1_components if isinstance(self.v1_components, Mapping) else {}
        self.v2_registry = v2_registry
        self.index = index
        self.diagnostics: list[Diagnostic] = []
        raw_components = model.get("components")
        self.original_components = [
            item for item in (raw_components if isinstance(raw_components, list) else []) if isinstance(item, Mapping)
        ]
        raw_links = model.get("links")
        self.original_links = [
            item for item in (raw_links if isinstance(raw_links, list) else []) if isinstance(item, Mapping)
        ]
        # 只修改副本：dry-run 不改变调用方传入的模型对象。
        self.components: list[dict] = [dict(item) for item in self.original_components]
        self.by_id: dict[str, dict] = {}
        self.converted_by_id: dict[str, dict] = {}
        self.pointers: dict[str, str] = {}
        self.converted: list[dict] = []
        self.links: list[dict] = []
        self.layout_nodes: dict[str, dict] = {}
        self.types: dict[str, dict] = {}
        self.topic_ids: dict[str, str] = {}
        self.topic_payloads: dict[str, str] = {}
        self.seen_links: set[tuple] = set()
        self.link_ids: dict[str, tuple] = {}
        self.wrapper: str | None = None
        self.incoming_data_ports: dict[str, list[str]] = {}

    # ---- 入口 -------------------------------------------------------------
    def run(self) -> tuple[dict, dict]:
        self._check_top_level()
        self._prepare_components()
        self._index_topics()
        self._collect_incoming_data_ports()
        for index, component in enumerate(self.components):
            self._convert_component(component, index)
        self._convert_links()
        self._synthesize_topic_routes()
        candidate = {
            "version": 2,
            "name": self.model.get("name", ""),
            "tick_ms": self.model.get("tick_ms", 1),
            "platform": self._platform(),
            "components": sorted(self.converted, key=lambda item: item["id"]),
            "links": sorted(self.links, key=lambda item: item["id"]),
        }
        if self.types:
            candidate["types"] = [self.types[key] for key in sorted(self.types)]
        build = self._build()
        if build is not None:
            candidate["build"] = build
        layout = {
            "version": 1,
            "nodes": {key: self.layout_nodes[key] for key in sorted(self.layout_nodes)},
            "views": {},
        }
        return candidate, layout

    # ---- 顶层 -------------------------------------------------------------
    def _check_top_level(self) -> None:
        for key in sorted(set(self.model) - V2_TOP_LEVEL):
            value = self.model[key]
            if key in LEGACY_FIELDS:
                entries = value if isinstance(value, list) else []
                if entries:
                    self.diagnostics.append(
                        _blocker(
                            "legacy-field",
                            f"旧字段 {key} 仍有 {len(entries)} 项，无法自动等价转换",
                            "逐项给出转换映射后再迁移；不能直接删除非空旧字段",
                            pointer=f"/{key}",
                        )
                    )
                continue
            self.diagnostics.append(
                _blocker(
                    "unknown-field",
                    f"v2 模型不接受顶层字段 {key}",
                    "确认该字段的去向后删除；执行语义不能借未知字段保留",
                    pointer=f"/{key}",
                )
            )
        name = self.model.get("name")
        if not isinstance(name, str) or not re.match(r"^[a-z][a-z0-9_]{0,23}$", name):
            self.diagnostics.append(
                _blocker(
                    "name-invalid",
                    f"工程名 {name!r} 不符合 v2 命名规则",
                    "改为 1–24 位小写字母/数字/下划线，且以字母开头",
                    pointer="/name",
                )
            )
        tick_ms = self.model.get("tick_ms", 1)
        if isinstance(tick_ms, bool) or not isinstance(tick_ms, int) or tick_ms < 1:
            self.diagnostics.append(
                _blocker("tick-invalid", f"tick_ms={tick_ms!r} 不是正整数", "改为 ≥1 的整数", pointer="/tick_ms")
            )

    def _build(self) -> dict | None:
        """把 v1 顶层 build 归一为 v2 必填结构；没有 build 时不凭空生成。"""
        raw = self.model.get("build")
        if not isinstance(raw, Mapping) or not raw:
            return None
        platform = self.model.get("platform")
        platform = platform if isinstance(platform, Mapping) else {}
        backend = "keil" if platform.get("keil_project") else "host_cmake"
        payload: dict[str, object] = {
            "backend": backend,
            "compiler_id": str(raw.get("compiler_id") or ("keil" if backend == "keil" else "gcc")),
            "configuration": str(raw.get("configuration") or "Debug"),
        }
        defines = raw.get("defines")
        if isinstance(defines, Mapping):
            payload["defines"] = {
                str(name): "" if value is None else str(value)
                for name, value in defines.items()
            }
        roots = raw.get("extra_include_roots")
        if isinstance(roots, list):
            payload["extra_include_roots"] = [str(item) for item in roots if isinstance(item, str)]
        project_file = raw.get("project_file")
        if isinstance(project_file, str):
            payload["project_file"] = project_file
        return payload

    def _platform(self) -> dict:
        raw = self.model.get("platform")
        raw = raw if isinstance(raw, Mapping) else {}
        kind = raw.get("kind")
        if kind not in ("host", "stm32"):
            if raw:
                self.diagnostics.append(
                    _warning(
                        "platform-kind-defaulted",
                        f"未知平台 {kind!r}，按 host 处理",
                        "确认目标平台后修正 platform.kind",
                        pointer="/platform/kind",
                    )
                )
            kind = "host"
        profile = "host_default" if kind == "host" else "stm32_default"
        if kind == "stm32":
            self.diagnostics.append(
                _warning(
                    "profile-placeholder",
                    "STM32 profile 尚未实现，迁移只保留占位 profile",
                    "M6 提供 profile 与目标构建门禁后再构建",
                    pointer="/platform",
                )
            )
        payload: dict[str, object] = {"kind": kind, "profile": profile}
        for key in (
            "generator",
            "ioc",
            "keil_project",
            "device",
            "cube_version",
            "toolchain",
            "source_roots",
            "scan_roots",
            "include_roots",
        ):
            if key in raw:
                payload[key] = raw[key]
        return payload

    # ---- 组件 -------------------------------------------------------------
    def _collect_incoming_data_ports(self) -> None:
        """记录进入通用适配件的真实 data 端口名，迁移时原样保留。"""
        for link in self.original_links:
            source = _split_endpoint(link.get("from"))
            target = _split_endpoint(link.get("to"))
            if source is None or target is None:
                continue
            if self._v1_output_channel(*source) != "data":
                continue
            node = self.by_id.get(target[0])
            if not isinstance(node, Mapping) or node.get("type") not in DECLARABLE_ADAPTERS:
                continue
            ports = self.incoming_data_ports.setdefault(target[0], [])
            if target[1] not in ports:
                ports.append(target[1])

    def _v1_output_channel(self, node_id: str, port_name: str) -> str | None:
        node = self.by_id.get(node_id)
        if not isinstance(node, Mapping):
            return None
        type_id = node.get("type")
        if type_id == "module":
            return self._module_projection_channel(node_id, port_name, "output")
        behavior = self.v1_components.get(type_id) if isinstance(type_id, str) else None
        behavior = behavior if isinstance(behavior, Mapping) else {}
        for port in behavior.get("outputs") or ():
            if isinstance(port, Mapping) and port.get("name") == port_name:
                return str(port.get("channel"))
        return None

    def _prepare_components(self) -> None:
        seen: set[str] = set()
        for index, component in enumerate(self.components):
            identifier = component.get("id")
            if not isinstance(identifier, str):
                self.diagnostics.append(
                    _blocker("component-id-missing", "组件缺少 id", "为每个组件补唯一 id", pointer=f"/components/{index}")
                )
                continue
            if identifier in seen:
                self.diagnostics.append(
                    _blocker(
                        "duplicate-component-id",
                        f"组件 id 重复：{identifier}",
                        "改名后再迁移；ID 是端口、槽位与话题引用的唯一依据",
                        pointer=f"/components/{index}",
                        node_id=identifier,
                    )
                )
                continue
            seen.add(identifier)
            self.by_id[identifier] = component
            self.pointers[identifier] = f"/components/{index}"

        modules = [item for item in self.components if item.get("type") == "module"]
        for module in modules:
            if isinstance(module.get("parent"), str):
                self.diagnostics.append(
                    _blocker(
                        "nested-module",
                        f"模块 {module.get('id')} 嵌套在 {module.get('parent')} 内",
                        "v2 只有两层；给出人工拆分建议后再迁移",
                        pointer=self.pointers.get(str(module.get("id"))),
                        node_id=str(module.get("id")),
                    )
                )
        root_nodes = [
            item
            for item in self.components
            if item.get("type") not in ROOT_TYPES and not isinstance(item.get("parent"), str)
        ]
        if not root_nodes:
            return
        if modules:
            for node in root_nodes:
                identifier = str(node.get("id"))
                self.diagnostics.append(
                    _blocker(
                        "orphan-node",
                        f"节点 {identifier} 不在任何模块内",
                        "把它移入目标 module；已有多个模块时不能自动判断归属",
                        pointer=self.pointers.get(identifier),
                        node_id=identifier,
                    )
                )
            return
        wrapper = "root_module"
        suffix = 2
        while wrapper in self.by_id:
            wrapper = f"root_module_{suffix}"
            suffix += 1
        module = {"id": wrapper, "type": "module"}
        source_dir = next(
            (name for name in ("src", "board") if (self.root / name).is_dir()), None
        )
        if source_dir:
            module["source_dir"] = source_dir
        self.components.append(module)
        self.by_id[wrapper] = module
        self.pointers[wrapper] = "/components"
        self.wrapper = wrapper
        for node in root_nodes:
            node["parent"] = wrapper
        self.diagnostics.append(
            _warning(
                "module-wrapped",
                f"根层可执行节点已包装进模块 {wrapper}",
                "保持原组件 ID；确认包装后没有跨模块引用",
                pointer="/components",
            )
        )

    def _index_topics(self) -> None:
        for component in self.original_components:
            if component.get("type") != "event.topic":
                continue
            props = component.get("props")
            props = props if isinstance(props, Mapping) else {}
            name = props.get("topic", props.get("name"))
            identifier = component.get("id")
            if not isinstance(name, str) or not name:
                self.diagnostics.append(
                    _blocker(
                        "topic-name-missing",
                        f"话题 {identifier} 缺少 name",
                        "话题名必须显式填写，并在全项目内唯一",
                        pointer=self.pointers.get(str(identifier)),
                        node_id=str(identifier),
                    )
                )
                continue
            if name in self.topic_ids:
                self.diagnostics.append(
                    _blocker(
                        "duplicate-topic-name",
                        f"话题名 {name} 重复",
                        "话题名必须全项目唯一；拆成不同名称",
                        pointer=self.pointers.get(str(identifier)),
                        node_id=str(identifier),
                    )
                )
                continue
            self.topic_ids[name] = str(identifier)

    def _convert_component(self, component: Mapping[str, object], index: int) -> None:
        type_id = component.get("type")
        identifier = component.get("id")
        if not isinstance(identifier, str) or not isinstance(type_id, str):
            return
        pointer = self.pointers.get(identifier, f"/components/{index}")
        raw_props = component.get("props")
        props = dict(raw_props) if isinstance(raw_props, Mapping) else {}
        behavior = self.v1_components.get(type_id)
        behavior = behavior if isinstance(behavior, Mapping) else {}
        definition = self.v2_registry.get(type_id)
        declared_ports = self._data_ports(behavior, identifier)

        if definition is None:
            self.diagnostics.append(
                _blocker(
                    "unsupported-component-type",
                    f"类型 {type_id} 不在 v2 注册表",
                    "先在 v2 注册表补充等价 preset，或手工替换为通用适配件",
                    pointer=pointer,
                    node_id=identifier,
                )
            )

        node: dict[str, object] = {"id": identifier, "type": type_id}
        if isinstance(component.get("label"), str):
            node["label"] = component["label"]
        if isinstance(component.get("parent"), str):
            node["parent"] = component["parent"]
        if type_id == "module":
            if isinstance(component.get("source_dir"), str):
                node["source_dir"] = component["source_dir"]
            if isinstance(component.get("init_after"), list):
                node["init_after"] = sorted(
                    item for item in component["init_after"] if isinstance(item, str)
                )

        if type_id == "event.topic":
            self._convert_topic(node, props, pointer, identifier)
        elif type_id in ("event.publisher", "event.subscriber"):
            self._convert_publisher(node, type_id, props, pointer, identifier)
        elif type_id in STATE_TYPES:
            if type_id == "state.state" and isinstance(props.get("initial"), str):
                initial = props["initial"].strip().lower()
                props = dict(props)
                props["initial"] = initial in ("yes", "true", "1")
                self.diagnostics.append(
                    _warning(
                        "initial-normalized",
                        f"状态 {identifier} 的 initial 由字符串 {initial!r} 归一为布尔值",
                        "v2 使用布尔 initial；确认初始状态选择正确",
                        pointer=f"{pointer}/props/initial",
                        node_id=identifier,
                    )
                )
            node["props"] = self._filter_props(
                props, definition, pointer, identifier, keep=("machine", "initial", "true_event", "false_event")
            )
        elif type_id in ("module", "task.tick", "task.init", "logic.if"):
            if props:
                node["props"] = self._filter_props(props, definition, pointer, identifier)
        else:
            binding, uses_context = self._binding(
                type_id, behavior, props, pointer, identifier, declared_ports
            )
            if binding is not None:
                node["bindings"] = {"run": binding}
            if uses_context and self.context is not None:
                node["context"] = {
                    "c_type": self.context.get("c_type"),
                    "header": self.context.get("header"),
                }
            if declared_ports and type_id in DECLARABLE_ADAPTERS:
                node["ports"] = declared_ports
            elif declared_ports:
                self.diagnostics.append(
                    _blocker(
                        "ports-not-declarable",
                        f"类型 {type_id} 在 v2 不能声明实例 data 端口（{len(declared_ports['inputs']) + len(declared_ports['outputs'])} 个）",
                        "补充等价 preset，或改用通用适配件承载这些端口",
                        pointer=pointer,
                        node_id=identifier,
                    )
                )
            remaining = {
                key: value
                for key, value in props.items()
                if key != behavior.get("function_binding", {}).get("property")
                and key not in ("run_fn", "read_fn", "write_fn")
            }
            if (
                uses_context
                and isinstance(node.get("context"), dict)
                and behavior.get("function_binding", {}).get("context") == "first_record_pointer"
                and self._declares_prop(behavior, "scale")
                and _is_number(remaining.get("scale"))
            ):
                node["context"]["initial"] = {"scale": remaining.pop("scale")}
                self.diagnostics.append(
                    _warning(
                        "prop-to-context-initial",
                        f"组件 {identifier} 的 scale 写入 context.initial",
                        "该属性由绑定上下文消费；确认字段事实与初值类型",
                        pointer=f"{pointer}/props/scale",
                        node_id=identifier,
                    )
                )
            if remaining:
                node["props"] = self._filter_props(remaining, definition, pointer, identifier)

        if "x" in component and "y" in component:
            x = component.get("x")
            y = component.get("y")
            if _is_number(x) and _is_number(y):
                self.layout_nodes[identifier] = {"x": x, "y": y}
            else:
                self.diagnostics.append(
                    _warning(
                        "layout-invalid",
                        f"组件 {identifier} 的坐标不是数字，未写入 layout",
                        "修正 x/y 后重新预检",
                        pointer=pointer,
                        node_id=identifier,
                    )
                )
        self.converted.append(node)
        self.converted_by_id[identifier] = node

    def _data_ports(self, behavior: Mapping[str, object], identifier: str | None = None) -> dict | None:
        inputs = [
            {"name": port["name"], "value_type": port.get("value_type", "f32")}
            for port in behavior.get("inputs") or ()
            if isinstance(port, Mapping) and port.get("channel") == "data" and isinstance(port.get("name"), str)
        ]
        observed = self.incoming_data_ports.get(identifier, []) if identifier else []
        if observed and len(observed) == len(inputs):
            # 旧样本的 data 端口名来自函数参数（如 raw/value）；原样保留，不强制改成 in。
            inputs = [
                {"name": name, "value_type": item.get("value_type", "f32")}
                for name, item in zip(observed, inputs)
            ]
        outputs = [
            {"name": port["name"], "value_type": port.get("value_type", "f32")}
            for port in behavior.get("outputs") or ()
            if isinstance(port, Mapping) and port.get("channel") == "data" and isinstance(port.get("name"), str)
        ]
        if not inputs and not outputs:
            return None
        return {"inputs": inputs, "outputs": outputs}

    @staticmethod
    def _declares_prop(behavior: Mapping[str, object], name: str) -> bool:
        props = behavior.get("props")
        if not isinstance(props, (list, tuple)):
            return False
        return any(isinstance(item, Mapping) and item.get("name") == name for item in props)

    def _filter_props(
        self,
        props: Mapping[str, object],
        definition,
        pointer: str,
        node_id: str,
        *,
        keep: tuple[str, ...] = (),
    ) -> dict:
        result: dict[str, object] = {}
        for key, value in props.items():
            allowed = key in keep or (definition is not None and definition.prop(key) is not None)
            if not allowed:
                self.diagnostics.append(
                    _blocker(
                        "prop-unsupported",
                        f"属性 {key} 在 v2 类型中不存在",
                        "删除会丢失语义；确认等价配置后再迁移",
                        pointer=f"{pointer}/props/{key}",
                        node_id=node_id,
                    )
                )
                continue
            if isinstance(value, (str, int, float, bool)):
                result[key] = value
            else:
                self.diagnostics.append(
                    _blocker(
                        "prop-type",
                        f"属性 {key} 不是标量",
                        "v2 只接受字符串/数字/布尔属性",
                        pointer=f"{pointer}/props/{key}",
                        node_id=node_id,
                    )
                )
        return result

    def _convert_topic(self, node: dict, props: dict, pointer: str, identifier: str) -> None:
        if isinstance(node.get("parent"), str):
            self.diagnostics.append(
                _blocker(
                    "topic-in-module",
                    f"话题 {identifier} 位于模块 {node['parent']} 内",
                    "v2 话题只能位于根层；移出模块后再迁移",
                    pointer=pointer,
                    node_id=identifier,
                )
            )
        known = {
            "topic",
            "name",
            "mode",
            "payload_type",
            "queue_depth",
            "overflow",
            "payload_c_type",
            "payload_c_header",
            "payload_publish_fn",
            "payload_subscribe_fn",
        }
        for key in sorted(set(props) - known):
            self.diagnostics.append(
                _blocker(
                    "prop-unsupported",
                    f"话题属性 {key} 在 v2 中不存在",
                    "确认该属性的去向；不能静默丢弃",
                    pointer=f"{pointer}/props/{key}",
                    node_id=identifier,
                )
            )
        name = self._topic_name(props)
        payload_type = props.get("payload_type", "void")
        mapped = payload_type
        if payload_type == "record":
            c_type = props.get("payload_c_type")
            header = props.get("payload_c_header")
            if not isinstance(c_type, str) or not _is_c_identifier(c_type):
                self.diagnostics.append(
                    _blocker(
                        "record-type-missing",
                        f"话题 {identifier} 的 record 载荷缺少合法 payload_c_type",
                        "补充 C 记录类型后再迁移",
                        pointer=pointer,
                        node_id=identifier,
                    )
                )
                mapped = "void"
            elif not isinstance(header, str) or not header:
                self.diagnostics.append(
                    _blocker(
                        "record-header-missing",
                        f"话题 {identifier} 的 record 载荷缺少 payload_c_header",
                        "在 types[] 中必须声明 C 头文件",
                        pointer=pointer,
                        node_id=identifier,
                    )
                )
                mapped = "void"
            else:
                record_id = _record_id(c_type, self.types)
                self.types[record_id] = {"id": record_id, "c_type": c_type, "header": header}
                mapped = f"record:{record_id}"
        node["props"] = {"name": name, "mode": props.get("mode", "latest"), "payload_type": mapped}
        if isinstance(props.get("queue_depth"), int) and not isinstance(props.get("queue_depth"), bool):
            node["props"]["queue_depth"] = props["queue_depth"]
        if isinstance(props.get("overflow"), str):
            node["props"]["overflow"] = props["overflow"]
        self.topic_payloads[str(identifier)] = str(mapped)
        self._attach_hooks(node, props, identifier, pointer)

    def _attach_hooks(self, node: dict, props: Mapping[str, object], identifier: str, pointer: str) -> None:
        publish, subscribe = self._hook_functions(identifier, props)
        if not publish and not subscribe:
            return
        if self.context is None or not self.context.get("accessor"):
            self.diagnostics.append(
                _blocker(
                    "context-accessor-required",
                    f"话题 {identifier} 的 record 转换函数需要 context accessor",
                    "提供 --context-accessor；迁移器不能猜全局指针",
                    pointer=pointer,
                    node_id=identifier,
                )
            )
            return
        hooks: dict[str, object] = {"context": dict(self.context)}
        if publish:
            hooks["publish"] = publish
        if subscribe:
            hooks["subscribe"] = subscribe
        for phase, function in (("publish", publish), ("subscribe", subscribe)):
            if not function:
                continue
            if self.index.find_definition(function) is None:
                self.diagnostics.append(
                    _blocker(
                        "hook-function-unverified",
                        f"话题 {identifier} 的 {phase} 转换函数 {function} 没有 verified 定义",
                        "补齐目标宏/include 上下文后重新索引；条件编译歧义不能生成",
                        pointer=pointer,
                        node_id=identifier,
                    )
                )
        node["hooks"] = hooks
        self.diagnostics.append(
            _warning(
                "hooks-converted",
                f"话题 {identifier} 的 record 转换函数已映射为 hooks",
                "确认 context accessor 与转换函数签名；生成前仍需 verified 事实",
                pointer=pointer,
                node_id=identifier,
            )
        )

    def _hook_functions(self, identifier: str, props: Mapping[str, object]) -> tuple[object, object]:
        publish = props.get("payload_publish_fn")
        subscribe = props.get("payload_subscribe_fn")
        if publish or subscribe:
            return publish, subscribe
        name = self._topic_name(props)
        for component in self.original_components:
            if component.get("type") not in ("event.publisher", "event.subscriber"):
                continue
            other = component.get("props")
            other = other if isinstance(other, Mapping) else {}
            if self._topic_name(other) != name:
                continue
            publish = publish or other.get("payload_publish_fn")
            subscribe = subscribe or other.get("payload_subscribe_fn")
        return publish, subscribe

    def _convert_publisher(
        self, node: dict, type_id: str, props: dict, pointer: str, identifier: str
    ) -> None:
        known = {
            "topic",
            "name",
            "payload_type",
            "payload_c_type",
            "payload_c_header",
            "payload_publish_fn",
            "payload_subscribe_fn",
        }
        for key in sorted(set(props) - known):
            self.diagnostics.append(
                _blocker(
                    "prop-unsupported",
                    f"{identifier} 的属性 {key} 在 v2 中不存在",
                    "确认该属性的去向；不能静默丢弃",
                    pointer=f"{pointer}/props/{key}",
                    node_id=identifier,
                )
            )
        name = self._topic_name(props)
        topic_id = self.topic_ids.get(name) if isinstance(name, str) else None
        if topic_id is None:
            self.diagnostics.append(
                _blocker(
                    "topic-ref-missing",
                    f"{identifier} 未引用已声明的话题 {name!r}",
                    "先添加同名 event.topic，或在 props.topic 填写已存在的话题名",
                    pointer=pointer,
                    node_id=identifier,
                )
            )
            node["props"] = {}
            return
        payload = self.topic_payloads.get(topic_id, props.get("payload_type", "void"))
        declared = props.get("payload_type")
        if declared is not None and isinstance(payload, str) and payload.startswith("record:"):
            if declared != "record":
                self.diagnostics.append(
                    _blocker(
                        "topic-payload-mismatch",
                        f"{identifier} 的载荷 {declared} 与话题的 record 载荷不一致",
                        "载荷类型由 topic_ref 唯一解析；删除重复声明",
                        pointer=pointer,
                        node_id=identifier,
                    )
                )
        elif declared is not None and declared != payload:
            self.diagnostics.append(
                _blocker(
                    "topic-payload-mismatch",
                    f"{identifier} 的载荷 {declared} 与话题 {payload} 不一致",
                    "载荷类型由 topic_ref 唯一解析；删除重复声明",
                    pointer=pointer,
                    node_id=identifier,
                )
            )
        node["props"] = {"topic_ref": topic_id}

    def _topic_name(self, props: Mapping[str, object]) -> object:
        return props.get("topic", props.get("name", ""))

    def _binding(
        self,
        type_id: str,
        behavior: Mapping[str, object],
        props: Mapping[str, object],
        pointer: str,
        node_id: str,
        declared_ports: Mapping[str, object] | None = None,
    ) -> tuple[dict | None, bool]:
        contract = behavior.get("function_binding")
        if not isinstance(contract, Mapping):
            return None, False
        property_name = contract.get("property")
        function = props.get(property_name) if isinstance(property_name, str) else None
        if not isinstance(function, str) or not function:
            self.diagnostics.append(
                _blocker(
                    "binding-empty",
                    f"节点 {node_id} 未绑定 C 函数",
                    f"填写 props.{property_name}；v2 生成要求显式 run 绑定",
                    pointer=f"{pointer}/props/{property_name}",
                    node_id=node_id,
                )
            )
            return None, False

        context = contract.get("context") == "first_record_pointer"
        declared_inputs = (
            declared_ports.get("inputs")
            if isinstance(declared_ports, Mapping) and isinstance(declared_ports.get("inputs"), list)
            else None
        )
        data_inputs = (
            [item for item in declared_inputs if isinstance(item, Mapping)]
            if declared_inputs is not None
            else [
                port
                for port in behavior.get("inputs") or ()
                if isinstance(port, Mapping) and port.get("channel") == "data" and isinstance(port.get("name"), str)
            ]
        )
        fact = self.index.find_definition(function)
        # 旧生成器按函数卡判断首参是否 context；有事实时以真实签名为准。
        # 没有 verified 定义时不臆造 context 参数，由 binding-unverified 阻断。
        if fact is None:
            context = False
        else:
            context = context and len(fact.params) == len(data_inputs) + 1
        args: list[dict] = []
        param = 0
        uses_context = False
        if context:
            args.append({"param": 0, "source": {"kind": "context"}})
            param = 1
            context_type = str(self.context.get("c_type", "")) if self.context else ""
            context_header = str(self.context.get("header", "")) if self.context else ""
            if not context_type or not context_header:
                self.diagnostics.append(
                    _blocker(
                        "context-required",
                        f"节点 {node_id} 的函数 {function} 依赖 first_record_pointer 上下文",
                        "提供 --context-type/--context-header；v1 模型没有声明 context 的 C 类型与头文件",
                        pointer=pointer,
                        node_id=node_id,
                    )
                )
            else:
                actual = _normalize_c_type(str(fact.params[0]))
                expected = _normalize_c_type(f"{context_type} *")
                if actual != expected:
                    self.diagnostics.append(
                        _blocker(
                            "context-signature",
                            f"函数 {function} 的首参 {fact.params[0]} 与 context {context_type} * 不一致",
                            "确认 --context-type 与源码 first_record_pointer 类型一致",
                            pointer=pointer,
                            node_id=node_id,
                        )
                    )
                else:
                    uses_context = True
        for port in data_inputs:
            args.append({"param": param, "source": {"kind": "port", "name": port["name"]}})
            param += 1
        if data_inputs:
            self.diagnostics.append(
                _warning(
                    "binding-arg-order-assumed",
                    f"节点 {node_id} 的参数按旧契约 data 输入顺序映射到 C 形参",
                    "参数同名类型时编译器无法发现接反；请人工核对",
                    pointer=pointer,
                    node_id=node_id,
                )
            )

        returns = contract.get("return")
        if returns == "data_output":
            output = contract.get("output")
            returns_view = {"kind": "value", "port": output if isinstance(output, str) else "out"}
        elif returns == "status":
            returns_view = {"kind": "status"}
        else:
            returns_view = {"kind": "void"}

        fact = self.index.find_definition(function)
        if fact is None:
            self.diagnostics.append(
                _blocker(
                    "binding-unverified",
                    f"函数 {function} 没有 verified 定义",
                    "补齐无条件可解析的 C 定义；条件编译或解析失败只能算 discovery",
                    pointer=pointer,
                    node_id=node_id,
                )
            )
        else:
            if len(fact.params) != len(args):
                self.diagnostics.append(
                    _blocker(
                        "binding-arity",
                        f"函数 {function} 需要 {len(fact.params)} 个参数，迁移映射出 {len(args)} 个",
                        "按真实 C 参数位置补齐映射；不能靠名字猜",
                        pointer=pointer,
                        node_id=node_id,
                    )
                )
            else:
                for item in args:
                    if item["source"]["kind"] != "port":
                        continue
                    port_name = item["source"]["name"]
                    port = next((entry for entry in data_inputs if entry.get("name") == port_name), None)
                    if port is None:
                        continue
                    actual = _normalize_c_type(str(fact.params[item["param"]]))
                    expected = SCALAR_C.get(str(port.get("value_type")), ())
                    if "*" in actual:
                        self.diagnostics.append(
                            _blocker(
                                "binding-type",
                                f"函数 {function} 的参数 {item['param']} 是指针，不能绑定标量端口 {port_name}",
                                "数据端口只接收标量；指针/上下文需要显式 context",
                                pointer=pointer,
                                node_id=node_id,
                            )
                        )
                    elif actual not in expected and actual not in {"bool", "_Bool"}:
                        self.diagnostics.append(
                            _warning(
                                "binding-type-unverified",
                                f"函数 {function} 的参数 {item['param']} 类型 {actual} 无法确认等价于 {port.get('value_type')}",
                                "补 typedef 证据或改用标准定宽类型",
                                pointer=pointer,
                                node_id=node_id,
                            )
                        )
            if returns_view["kind"] == "value" and _normalize_c_type(str(fact.return_type)) == "void":
                self.diagnostics.append(
                    _blocker(
                        "binding-return",
                        f"函数 {function} 返回 void，但旧契约声明 data_output",
                        "确认返回方式；不能靠隐式转换生成",
                        pointer=pointer,
                        node_id=node_id,
                    )
                )
        return {"function": function, "args": args, "returns": returns_view}, uses_context

    # ---- 连线 -------------------------------------------------------------
    def _convert_links(self) -> None:
        for index, link in enumerate(self.original_links):
            pointer = f"/links/{index}"
            source_raw = link.get("from")
            target_raw = link.get("to")
            source = _split_endpoint(source_raw)
            target = _split_endpoint(target_raw)
            if source is None or target is None:
                self.diagnostics.append(
                    _blocker(
                        "link-endpoint-invalid",
                        "连线端点必须是 `节点.端口` 字符串",
                        "按 v1 端点格式修正；迁移不接受空端点",
                        pointer=pointer,
                    )
                )
                continue
            if source[0] not in self.by_id or target[0] not in self.by_id:
                missing = source[0] if source[0] not in self.by_id else target[0]
                self.diagnostics.append(
                    _blocker(
                        "link-node-missing",
                        f"连线引用了不存在的节点 {missing}",
                        "修正端点或删除该连线",
                        pointer=pointer,
                    )
                )
                continue
            source = (source[0], _rename_port(source[0], source[1], self.by_id[source[0]], "output"))
            target = (target[0], _rename_port(target[0], target[1], self.by_id[target[0]], "input"))
            source_channel = self._port_channel(source, "output")
            target_channel = self._port_channel(target, "input")
            if source_channel is None or target_channel is None:
                self.diagnostics.append(
                    _blocker(
                        "unknown-port",
                        f"连线端点不在端口契约中：{source[0]}.{source[1]} → {target[0]}.{target[1]}",
                        "旧样本可能早于当前契约；先确认正确端口，不能猜重命名",
                        pointer=pointer,
                    )
                )
                continue
            if source_channel != target_channel:
                self.diagnostics.append(
                    _blocker(
                        "channel-mismatch",
                        f"连线通道不一致：{source_channel} → {target_channel}",
                        "event 与 data 不可互连",
                        pointer=pointer,
                    )
                )
                continue
            kind = (
                "transition"
                if self.by_id[source[0]].get("type") in STATE_TYPES
                and self.by_id[target[0]].get("type") in STATE_TYPES
                else "connection"
            )
            key = (source[0], source[1], target[0], target[1], kind)
            if key in self.seen_links:
                self.diagnostics.append(
                    _blocker(
                        "duplicate-link",
                        f"重复连线：{source[0]}.{source[1]} → {target[0]}.{target[1]}",
                        "同一对端口只保留一条连线",
                        pointer=pointer,
                    )
                )
                continue
            self.seen_links.add(key)
            entry: dict[str, object] = {
                "id": self._link_id(kind, source, target),
                "kind": kind,
                "channel": source_channel,
                "from": {"node": source[0], "port": source[1]},
                "to": {"node": target[0], "port": target[1]},
            }
            if kind == "connection" and source_channel == "data":
                read = link.get("read")
                if read in ("current", "previous"):
                    entry["read"] = read
            if kind == "transition":
                priority = link.get("priority", 0)
                if isinstance(priority, bool) or not isinstance(priority, int):
                    priority = 0
                if "priority" not in link:
                    self.diagnostics.append(
                        _warning(
                            "state-priority-defaulted",
                            "迁移边缺少 priority，按 0 处理",
                            "多个迁移竞争时确认实际优先顺序",
                            pointer=pointer,
                        )
                    )
                entry["priority"] = priority
            self.links.append(entry)

    def _synthesize_topic_routes(self) -> None:
        """v1 允许 topic_ref 隐式路由；v2 根图需要显式投影连线，缺失时补齐。"""
        synthesized: dict[str, int] = {}
        for node in self.converted:
            type_id = node.get("type")
            if type_id not in ("event.publisher", "event.subscriber"):
                continue
            props = node.get("props")
            props = props if isinstance(props, Mapping) else {}
            topic_id = props.get("topic_ref")
            parent = node.get("parent")
            if not isinstance(topic_id, str) or not isinstance(parent, str):
                continue
            payload = self.topic_payloads.get(topic_id, "void")
            identifier = node["id"]
            if type_id == "event.publisher":
                routes = [
                    ((parent, f"publish_{identifier}"), (topic_id, "pub"), "event"),
                ]
                if payload != "void":
                    routes.append(
                        ((parent, f"publish_{identifier}_payload"), (topic_id, "payload"), "data")
                    )
            else:
                routes = [
                    ((topic_id, "sub"), (parent, f"subscribe_{identifier}"), "event"),
                ]
                if payload != "void":
                    routes.append(
                        ((topic_id, "payload"), (parent, f"subscribe_{identifier}_payload"), "data")
                    )
            for source, target, channel in routes:
                key = (source[0], source[1], target[0], target[1], "connection")
                if key in self.seen_links:
                    continue
                self.seen_links.add(key)
                self.links.append(
                    {
                        "id": self._link_id("connection", source, target),
                        "kind": "connection",
                        "channel": channel,
                        "from": {"node": source[0], "port": source[1]},
                        "to": {"node": target[0], "port": target[1]},
                    }
                )
                synthesized[topic_id] = synthesized.get(topic_id, 0) + 1
        for topic_id in sorted(synthesized):
            self.diagnostics.append(
                _warning(
                    "topic-route-synthesized",
                    f"话题 {topic_id} 的 {synthesized[topic_id]} 条根图投影连线由迁移器补齐",
                    "v1 依赖 topic_ref 隐式路由；确认补齐后的根图走线符合预期",
                    pointer=self.pointers.get(topic_id),
                    node_id=topic_id,
                )
            )

    def _port_channel(self, endpoint: tuple[str, str], direction: str) -> str | None:
        node_id, port_name = endpoint
        component = self.by_id.get(node_id)
        if component is None:
            return None
        converted = self.converted_by_id.get(node_id, {})
        ports = converted.get("ports") if isinstance(converted, Mapping) else None
        if isinstance(ports, Mapping):
            key = "outputs" if direction == "output" else "inputs"
            for port in ports.get(key) or ():
                if isinstance(port, Mapping) and port.get("name") == port_name:
                    return "data"
        type_id = component.get("type")
        definition = self.v2_registry.get(type_id) if isinstance(type_id, str) else None
        if type_id == "event.topic":
            converted = self.converted_by_id.get(node_id, {})
            payload_type = converted.get("props", {}).get("payload_type", "void")
            if port_name == "payload" and payload_type == "void":
                return None
        if type_id in ("event.publisher", "event.subscriber") and port_name == "payload":
            converted = self.converted_by_id.get(node_id, {})
            topic_id = converted.get("props", {}).get("topic_ref")
            payload_type = self.topic_payloads.get(topic_id, "void") if topic_id else "void"
            if payload_type == "void":
                return None
        if definition is not None and type_id != "module":
            port = definition.port(port_name, direction)
            return port.channel if port is not None else None
        if type_id == "module":
            return self._module_projection_channel(node_id, port_name, direction)
        behavior = self.v1_components.get(type_id) if isinstance(type_id, str) else None
        behavior = behavior if isinstance(behavior, Mapping) else {}
        key = "outputs" if direction == "output" else "inputs"
        for port in behavior.get(key) or ():
            if isinstance(port, Mapping) and port.get("name") == port_name:
                return str(port.get("channel"))
        return None

    def _module_projection_channel(self, module_id: str, port_name: str, direction: str) -> str | None:
        for component in self.by_id.values():
            if component.get("parent") != module_id:
                continue
            identifier = component.get("id")
            type_id = component.get("type")
            if direction == "output" and type_id == "event.publisher":
                if port_name == f"publish_{identifier}":
                    return "event"
                if port_name == f"publish_{identifier}_payload":
                    topic = self.topic_ids.get(str(self._topic_name(component.get("props") or {})))
                    payload = self.topic_payloads.get(topic, "void") if topic else "void"
                    return "data" if payload != "void" else None
            if direction == "input" and type_id == "event.subscriber":
                if port_name == f"subscribe_{identifier}":
                    return "event"
                if port_name == f"subscribe_{identifier}_payload":
                    topic = self.topic_ids.get(str(self._topic_name(component.get("props") or {})))
                    payload = self.topic_payloads.get(topic, "void") if topic else "void"
                    return "data" if payload != "void" else None
        return None

    def _link_id(self, kind: str, source: tuple[str, str], target: tuple[str, str]) -> str:
        raw = f"{kind}_{source[0]}_{source[1]}__{target[0]}_{target[1]}"
        prefix = "l" if kind == "connection" else "tr"
        safe = re.sub(r"[^a-z0-9_]+", "_", raw.lower()).strip("_")
        if not safe or not safe[0].isalpha():
            safe = f"{prefix}_{safe}"
        if len(safe) > 64:
            safe = safe[:48].rstrip("_") + "_" + digest(raw)[:12]
        candidate = safe
        suffix = 2
        while candidate in self.link_ids and self.link_ids[candidate] != (source, target):
            candidate = f"{safe[:56]}_{suffix}"
            suffix += 1
        self.link_ids[candidate] = (source, target)
        return candidate


def _split_endpoint(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str):
        return None
    node, separator, port = value.partition(".")
    if not separator or not node or not port:
        return None
    return node, port


def _rename_port(node_id: str, port: str, component: Mapping[str, object], direction: str) -> str:
    """v1 publisher 的输入 in 在 v2 叫 run（§8.5）。"""
    if direction == "input" and component.get("type") == "event.publisher" and port == "in":
        return "run"
    return port


def _normalize_c_type(value: str) -> str:
    tokens = value.replace("*", " * ").split()
    return " ".join(token for token in tokens if token not in {"const", "volatile"})


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_c_identifier(value: str) -> bool:
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$", value))


def _record_id(c_type: str, existing: Mapping[str, dict]) -> str:
    base = re.sub(r"(?<!^)(?=[A-Z])", "_", c_type).lower()
    base = re.sub(r"[^a-z0-9_]+", "_", base).strip("_") or "record"
    if not base[0].isalpha():
        base = f"r_{base}"
    candidate = base[:64]
    suffix = 2
    while candidate in existing and existing[candidate]["c_type"] != c_type:
        candidate = f"{base[:56]}_{suffix}"
        suffix += 1
    return candidate
