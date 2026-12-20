"""图解析：把合法模型解析成 ResolvedGraphView（§5–§7、§17.3、§23.4）。

边界：
- 只读模型与注册表，不读源码、不读 efw.json、不写盘、不生成 C。
- 端口来自注册表；通用适配件可用实例 ports 声明 data 端口，控制端口不可改写。
- 绑定只做结构与契约校验；C 签名验证属于 M2 的源码证据阶段，本模块不伪造签名。
- 有 error 时仍返回可用的部分图，供 UI 定位；调用方不得据此生成产物。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Mapping

from efw_studio.compiler.api import (
    EFW0101,
    EFW0103,
    EFW0200,
    EFW0210,
    EFW0211,
    EFW0300,
    EFW0301,
    EFW0302,
    EFW0303,
    EFW0310,
    EFW0311,
    EFW0321,
    EFW0322,
    EFW0330,
    EFW0340,
    CompileOptions,
    Diagnostic,
    DiagnosticLocation,
    ProjectSnapshot,
    ResolveResult,
    sort_diagnostics,
)
from efw_studio.compiler.canonical import digest
from efw_studio.compiler.registry import ComponentDefinition, PortDefinition, ResolvedRegistry
from efw_studio.compiler.providers import binding_provider_for_kind

MODEL_FILE = "efw.json"
GRAPH_VERSION = 1
ROOT_TYPES = frozenset({"module", "event.topic"})
TOPIC_TYPES = frozenset({"event.topic", "event.publisher", "event.subscriber"})
DATA = "data"
EVENT = "event"
NUMERIC_TYPES = frozenset({"i8", "u8", "i16", "u16", "i32", "u32", "f32"})
STATE_TYPES = frozenset({"state.state", "state.branch"})
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _normalize_c_type(value: str) -> str:
    tokens = value.replace("*", " * ").split()
    return " ".join(token for token in tokens if token not in {"const", "volatile"})


@dataclass(frozen=True)
class ResolvedGraph:
    nodes: tuple[dict, ...]
    bindings: tuple[dict, ...] = ()
    contexts: tuple[dict, ...] = ()
    records: tuple[dict, ...] = ()
    slots: tuple[dict, ...] = ()
    topics: tuple[dict, ...] = ()
    tasks: tuple[dict, ...] = ()
    # 已通过校验的原始连线，仅供调度内部使用；不进入 IR/JSON（§23.4 闭合结构）。
    links: tuple[Mapping[str, object], ...] = field(default=(), repr=False, compare=False)

    def as_dict(self) -> dict[str, object]:
        return {
            "version": GRAPH_VERSION,
            "nodes": list(self.nodes),
            "bindings": list(self.bindings),
            "contexts": list(self.contexts),
            "records": list(self.records),
            "slots": list(self.slots),
            "topics": list(self.topics),
            "tasks": list(self.tasks),
        }


class _Resolver:
    def __init__(
        self,
        model: Mapping[str, object],
        registry: ResolvedRegistry,
        options: CompileOptions,
        source_index: object | None = None,
    ):
        self.model = model
        self.registry = registry
        self.options = options
        self.source_index = source_index
        self.diagnostics: list[Diagnostic] = []
        self.sources: dict[str, Mapping[str, object]] = {}
        self.pointers: dict[str, str] = {}
        self.definitions: dict[str, ComponentDefinition] = {}
        self.nodes: dict[str, dict] = {}
        self.inputs: dict[str, dict[str, dict]] = {}
        self.outputs: dict[str, dict[str, dict]] = {}
        self.consumers: dict[tuple[str, str], list[str]] = {}
        self.owners: dict[str, str] = {}
        self.tasks: list[dict] = []
        self.slots: dict[tuple[str, str], dict] = {}
        self.links: list[Mapping[str, object]] = []

    # ---- 诊断 -------------------------------------------------------------
    def error(
        self,
        code: str,
        message: str,
        hint: str,
        reason: str,
        *,
        node_id: str | None = None,
        link_id: str | None = None,
        port: str | None = None,
        pointer: str | None = None,
    ) -> None:
        if pointer is None and node_id and node_id in self.pointers:
            pointer = self.pointers[node_id]
        location = DiagnosticLocation(
            file=MODEL_FILE, json_pointer=pointer, node_id=node_id, link_id=link_id, port=port
        )
        subject = (
            f"component:{node_id}"
            if node_id
            else (f"link:{link_id}" if link_id else f"pointer:{pointer or '/'}")
        )
        self.diagnostics.append(
            Diagnostic(
                code=code,
                level="error",
                phase="resolve",
                message=message,
                hint=hint,
                location=location,
                subject=subject,
                reason=reason,
            )
        )

    # ---- 入口 -------------------------------------------------------------
    def run(self) -> ResolvedGraph:
        if self.options.optimize_slots:
            self.error(
                EFW0340,
                "槽位优化开关当前不可用",
                "关闭 optimize_slots；首版保留全部输出槽位",
                "optimize-slots",
                pointer="/",
            )
        self._index_components()
        self._resolve_nodes()
        self._validate_module_init_after()
        self._project_modules()
        self._validate_links()
        self._assign_tasks()
        self._check_topic_runtime()
        self._validate_state_groups()
        self._build_slots()
        self._check_records()
        return ResolvedGraph(
            nodes=tuple(self.nodes[key] for key in sorted(self.nodes)),
            bindings=self._build_bindings(),
            records=self._build_records(),
            contexts=self._build_contexts(),
            slots=tuple(self.slots[key] for key in sorted(self.slots)),
            topics=self._build_topics(),
            tasks=tuple(sorted(self.tasks, key=lambda item: item["id"])),
            links=tuple(self.links),
        )

    # ---- 组件索引 ---------------------------------------------------------
    def _index_components(self) -> None:
        components = self.model.get("components")
        if not isinstance(components, list):
            return
        for index, component in enumerate(components):
            if not isinstance(component, Mapping):
                continue
            identifier = component.get("id")
            if not isinstance(identifier, str):
                continue
            self.pointers[identifier] = f"/components/{index}"
            if identifier in self.sources:
                self.error(
                    EFW0103,
                    f"组件 ID 重复：{identifier}",
                    "改名后再检查；ID 是端口、槽位与话题引用的唯一依据",
                    "duplicate-component-id",
                    node_id=identifier,
                )
                continue
            self.sources[identifier] = component

    def module_ids(self) -> tuple[str, ...]:
        return tuple(
            key for key in sorted(self.sources) if self.sources[key].get("type") == "module"
        )

    def _is_module(self, identifier: object) -> bool:
        if not isinstance(identifier, str):
            return False
        component = self.sources.get(identifier)
        return bool(component) and component.get("type") == "module"

    # ---- 节点与端口 -------------------------------------------------------
    def _resolve_nodes(self) -> None:
        self._prepare_nodes()
        for identifier, node in self.nodes.items():
            node["binding_status"] = self._binding_status(
                identifier, self.definitions[identifier], self.sources[identifier]
            )

    def _prepare_nodes(self) -> None:
        for identifier in sorted(self.sources):
            component = self.sources[identifier]
            type_id = component.get("type")
            definition = self.registry.get(type_id) if isinstance(type_id, str) else None
            if definition is None:
                self.error(
                    EFW0200,
                    f"未知组件类型：{type_id}",
                    "使用注册表中的已冻结类型；未实现的预设不会被降级处理",
                    "unknown-component-type",
                    node_id=identifier,
                )
                continue
            self.definitions[identifier] = definition
            parent = component.get("parent")
            if parent is None:
                if definition.id not in ROOT_TYPES:
                    self.error(
                        EFW0310,
                        f"节点 {identifier} 不在模块内",
                        "可执行节点必须放在 module 内；根图只允许 module 与 event.topic",
                        "node-outside-module",
                        node_id=identifier,
                    )
            elif not self._is_module(parent):
                self.error(
                    EFW0310,
                    f"父节点 {parent} 不是模块",
                    "parent 必须指向本文件中的 module 节点",
                    "parent-not-module",
                    node_id=identifier,
                )
            props = self._resolve_props(identifier, definition, component)
            declared_ports = component.get("ports")
            if isinstance(declared_ports, Mapping) and definition.port_policy != "instance_data":
                self.error(
                    EFW0200,
                    f"组件 {definition.id} 不允许声明实例 data 端口",
                    "只有 port_policy=instance_data 的适配件可以在实例上声明 ports",
                    "instance-ports-not-allowed",
                    node_id=identifier,
                )
            if definition.id in TOPIC_TYPES:
                self._check_payload_type(identifier, props)
            inputs = self._resolve_ports(identifier, definition, component, props, "input")
            outputs = self._resolve_ports(identifier, definition, component, props, "output")
            node = {
                "id": identifier,
                "type": definition.id,
                "role": definition.role,
                "execution_kind": definition.execution_kind,
                "props": props,
                "inputs": inputs,
                "outputs": outputs,
            }
            if definition.description:
                node["description"] = definition.description
            if isinstance(parent, str):
                node["parent"] = parent
            if definition.implementation:
                node["implementation"] = definition.implementation
            if definition.native:
                node["native"] = definition.native
            if definition.resource_binding:
                node["resource_binding"] = dict(definition.resource_binding)
            if definition.id == "module":
                declared_after = component.get("init_after")
                node["init_after"] = (
                    sorted({item for item in declared_after if isinstance(item, str)})
                    if isinstance(declared_after, list)
                    else []
                )
            self.nodes[identifier] = node
            self.inputs[identifier] = {port["name"]: port for port in inputs}
            self.outputs[identifier] = {port["name"]: port for port in outputs}

    def _resolve_props(
        self, identifier: str, definition: ComponentDefinition, component: Mapping[str, object]
    ) -> dict[str, object]:
        props: dict[str, object] = dict(definition.default_props())
        declared = component.get("props")
        if not isinstance(declared, Mapping):
            return props
        pointer = self.pointers.get(identifier, "")
        for name, value in declared.items():
            spec = definition.prop(name)
            if spec is None:
                self.error(
                    EFW0200,
                    f"组件 {definition.id} 不接受属性 {name}",
                    "删除未声明属性，或改用实例 ports/bindings 表达",
                    "unknown-prop",
                    node_id=identifier,
                    pointer=f"{pointer}/props/{name}",
                )
                continue
            if self._check_prop_value(identifier, spec, name, value, pointer):
                props[name] = value
        return props

    def _check_prop_value(self, identifier, spec, name, value, pointer) -> bool:
        if spec.kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                reason, message = "prop-type", f"属性 {name} 必须是数字"
            elif spec.minimum is not None and value < spec.minimum:
                reason, message = "prop-range", f"属性 {name} 小于下限 {spec.minimum}"
            elif spec.maximum is not None and value > spec.maximum:
                reason, message = "prop-range", f"属性 {name} 大于上限 {spec.maximum}"
            else:
                return True
        elif spec.kind == "bool":
            if isinstance(value, bool):
                return True
            reason, message = "prop-type", f"属性 {name} 必须是布尔值"
        elif spec.kind == "select":
            if value in spec.options:
                return True
            reason, message = "prop-options", f"属性 {name} 不是允许的枚举值"
        else:
            if isinstance(value, str):
                return True
            reason, message = "prop-type", f"属性 {name} 必须是文本"
        self.error(
            EFW0101,
            message,
            "按注册表声明的类型与范围修正属性",
            reason,
            node_id=identifier,
            pointer=f"{pointer}/props/{name}",
        )
        return False

    def _check_payload_type(self, identifier: str, props: Mapping[str, object]) -> None:
        value = props.get("payload_type", "void")
        if value == "void" or value == "bool" or value in NUMERIC_TYPES:
            return
        if isinstance(value, str) and value.startswith("record:"):
            record_id = value.split(":", 1)[1]
            if record_id in self._record_ids():
                return
            self.error(
                EFW0301,
                f"{identifier} 引用了未声明的记录类型 {record_id}",
                "在 types[] 中声明 id/c_type/header",
                "topic-record-unknown",
                node_id=identifier,
            )
            return
        self.error(
            EFW0301,
            f"{identifier} 的 payload_type={value!r} 不是合法数据类型",
            "使用 void、标量或 record:<id>",
            "payload-type-invalid",
            node_id=identifier,
        )

    def _resolve_ports(
        self,
        identifier: str,
        definition: ComponentDefinition,
        component: Mapping[str, object],
        props: Mapping[str, object],
        direction: str,
    ) -> list[dict]:
        base = list(definition.inputs if direction == "input" else definition.outputs)
        declared = component.get("ports") if definition.port_policy == "instance_data" else None
        if isinstance(declared, Mapping) and declared:
            control = [port for port in base if port.channel == EVENT]
            instance = self._instance_ports(identifier, definition, declared, direction)
            base = control + instance
        if definition.id in TOPIC_TYPES:
            base = self._mask_payload(identifier, definition.id, base, props)
        ports = [self._port_payload(port) for port in base]
        if definition.id == "event.publisher" and self._topic_publish_hook(props):
            for port in ports:
                if port["name"] == "payload":
                    port["required"] = False
        return ports

    def _topic_publish_hook(self, props: Mapping[str, object]) -> bool:
        topic_ref = props.get("topic_ref")
        if not isinstance(topic_ref, str):
            return False
        hooks = self.sources.get(topic_ref, {}).get("hooks")
        return isinstance(hooks, Mapping) and isinstance(hooks.get("publish"), str)
    def _instance_ports(
        self, identifier: str, definition: ComponentDefinition, declared: Mapping, direction: str
    ) -> list[PortDefinition]:
        key = "inputs" if direction == "input" else "outputs"
        control_names = {port.name for port in definition.inputs + definition.outputs if port.channel == EVENT}
        ports: list[PortDefinition] = []
        seen: set[str] = set()
        entries = declared.get(key)
        if not isinstance(entries, list):
            return ports
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            name = entry.get("name")
            value_type = entry.get("value_type")
            if not isinstance(name, str) or not isinstance(value_type, str):
                continue
            if name in control_names or name in seen:
                self.error(
                    EFW0103,
                    f"实例端口名冲突：{name}",
                    "实例 data 端口不能与控制端口或同向端口重名",
                    "port-name-conflict",
                    node_id=identifier,
                    port=name,
                )
                continue
            seen.add(name)
            ports.append(
                PortDefinition(
                    name=name,
                    channel=DATA,
                    value_type=value_type,
                    label=entry.get("label") if isinstance(entry.get("label"), str) else "",
                    required=direction == "input",
                )
            )
        return ports

    def _mask_payload(
        self, identifier: str, type_id: str, ports: list[PortDefinition], props: Mapping[str, object]
    ) -> list[PortDefinition]:
        payload_type = self._payload_type(type_id, props)
        if not isinstance(payload_type, str):
            return ports
        if payload_type == "void":
            return [port for port in ports if port.name != "payload"]
        return [
            PortDefinition(
                name=port.name,
                channel=port.channel,
                value_type=payload_type if port.name == "payload" else port.value_type,
                label=port.label,
                description=port.description,
                required=port.required,
            )
            for port in ports
        ]

    def _payload_type(self, type_id: str, props: Mapping[str, object]) -> object:
        """publisher/subscriber 的载荷类型由 topic_ref 唯一解析（§8.5）。"""
        if type_id != "event.topic":
            topic_ref = props.get("topic_ref")
            topic = self.sources.get(topic_ref) if isinstance(topic_ref, str) else None
            if topic is not None and topic.get("type") == "event.topic":
                topic_props = topic.get("props")
                value = topic_props.get("payload_type", "void") if isinstance(topic_props, Mapping) else "void"
                return value if isinstance(value, str) else "void"
        return props.get("payload_type", "void")

    @staticmethod
    def _port_payload(port: PortDefinition) -> dict:
        payload = {
            "name": port.name,
            "label": port.label or port.name,
            "channel": port.channel,
            "value_type": port.value_type,
            "required": port.required,
        }
        if port.description:
            payload["description"] = port.description
        return payload

    def _validate_module_init_after(self) -> None:
        modules = set(self.module_ids())
        state: dict[str, int] = {}

        def visit(module: str, path: tuple[str, ...]) -> None:
            if state.get(module) == 2:
                return
            if state.get(module) == 1:
                cycle = path[path.index(module):] if module in path else (module,)
                self.error(
                    EFW0322,
                    f"模块初始化依赖形成环：{' -> '.join(cycle + (module,))}",
                    "删除 init_after 中的循环引用",
                    "init-after-cycle",
                    node_id=module,
                )
                return
            state[module] = 1
            for dependency in self.nodes[module].get("init_after", []):
                if dependency in self.nodes:
                    visit(dependency, path + (module,))
            state[module] = 2

        for module in sorted(modules):
            for dependency in self.nodes[module].get("init_after", []):
                if dependency == module:
                    self.error(
                        EFW0322,
                        f"模块 {module} 不能 init_after 自己",
                        "删除自引用",
                        "init-after-self",
                        node_id=module,
                    )
                elif dependency not in modules:
                    self.error(
                        EFW0322,
                        f"模块 {module} 的 init_after 引用了不存在的模块 {dependency}",
                        "init_after 只能引用本文件中的 module ID",
                        "init-after-unknown",
                        node_id=module,
                    )
        for module in sorted(modules):
            visit(module, ())

    # ---- 绑定 -------------------------------------------------------------
    @staticmethod
    def _normalize_execution_entrypoint(value: object) -> Mapping[str, object] | None:
        """把组件描述符里的简写入口归一化为蓝图 binding。"""
        if isinstance(value, str):
            return {
                "function": value,
                "args": [],
                "returns": {"kind": "void"},
            }
        if isinstance(value, Mapping):
            return dict(value)
        return None

    def _effective_bindings(
        self,
        definition: ComponentDefinition,
        component: Mapping[str, object],
    ) -> Mapping[str, Mapping[str, object]]:
        """合并组件默认入口与实例覆盖；实例 binding 优先。"""
        effective: dict[str, Mapping[str, object]] = {}
        execution = definition.execution
        if isinstance(execution, Mapping):
            entrypoints = execution.get("entrypoints")
            if isinstance(entrypoints, Mapping):
                for phase, raw in entrypoints.items():
                    normalized = self._normalize_execution_entrypoint(raw)
                    if normalized is not None:
                        effective[str(phase)] = normalized
        instance_bindings = component.get("bindings")
        if isinstance(instance_bindings, Mapping):
            for phase, raw in instance_bindings.items():
                if isinstance(raw, Mapping):
                    effective[str(phase)] = raw
        return effective

    def _binding_status(
        self, identifier: str, definition: ComponentDefinition, component: Mapping[str, object]
    ) -> str:
        provider = binding_provider_for_kind(definition.execution_kind)
        if provider is None or not provider.binding:
            return "not_applicable"
        bindings = self._effective_bindings(definition, component)
        contract = definition.binding_contract
        if not isinstance(bindings, Mapping) or "run" not in bindings:
            self.error(
                EFW0210,
                f"{definition.id} 缺少 run 绑定",
                "为适配件的执行阶段选择 src/ 中的 C 函数",
                "run-missing",
                node_id=identifier,
            )
            return "missing"
        valid = True
        for phase in ("init", "run", "stop"):
            binding = bindings.get(phase)
            if not isinstance(binding, Mapping):
                continue
            if contract is not None:
                optional = contract.init_optional if phase == "init" else contract.stop_optional
                if phase != "run" and not optional:
                    self.error(
                        EFW0210,
                        f"{definition.id} 不允许 {phase} 阶段绑定",
                        "按注册表契约只绑定允许的阶段",
                        f"{phase}-not-allowed",
                        node_id=identifier,
                    )
                    valid = False
            valid = self._check_binding(identifier, phase, binding, contract) and valid
        return "valid" if valid else "invalid"

    def _check_binding(
        self, identifier: str, phase: str, binding: Mapping, contract
    ) -> bool:
        valid = True
        inputs = self.inputs.get(identifier, {})
        outputs = self.outputs.get(identifier, {})
        props = self.nodes.get(identifier, {}).get("props", {})
        params: set[int] = set()
        seen_context = False
        for argument in binding.get("args") or []:
            index = argument["param"]
            if index in params:
                self.error(
                    EFW0211,
                    f"{phase} 绑定参数 {index} 重复映射",
                    "每个 C 参数恰好映射一次",
                    "duplicate-param",
                    node_id=identifier,
                )
                valid = False
            params.add(index)
            source = argument["source"]
            kind = source["kind"]
            if phase != "run" and kind in ("port", "output"):
                self.error(
                    EFW0211,
                    f"{phase} 绑定不能依赖运行期数据",
                    "init/stop 只允许 context 或 prop 参数",
                    "lifecycle-data-arg",
                    node_id=identifier,
                )
                valid = False
                continue
            if kind == "port":
                port = inputs.get(source["name"])
                if port is None or port["channel"] != DATA:
                    self.error(
                        EFW0211,
                        f"绑定引用了不存在的 data 输入 {source['name']}",
                        "只能把 data 输入端口映射为函数参数",
                        "unknown-port-arg",
                        node_id=identifier,
                        port=source.get("name"),
                    )
                    valid = False
            elif kind == "output":
                port = outputs.get(source["port"])
                if port is None or port["channel"] != DATA:
                    self.error(
                        EFW0211,
                        f"绑定引用了不存在的 data 输出 {source['port']}",
                        "只能把 data 输出端口作为参数来源",
                        "unknown-output-arg",
                        node_id=identifier,
                        port=source.get("port"),
                    )
                    valid = False
            elif kind == "prop":
                if source["name"] not in props:
                    self.error(
                        EFW0211,
                        f"绑定引用了不存在的属性 {source['name']}",
                        "参数来源必须是该实例已声明的 prop",
                        "unknown-prop-arg",
                        node_id=identifier,
                    )
                    valid = False
            elif kind == "context":
                if contract is not None and not contract.context_allowed:
                    self.error(
                        EFW0211,
                        f"{phase} 绑定不允许传入 context",
                        "该组件契约不接受上下文参数",
                        "context-not-allowed",
                        node_id=identifier,
                    )
                    valid = False
                elif not isinstance(self.sources.get(identifier, {}).get("context"), Mapping):
                    self.error(
                        EFW0211,
                        f"节点 {identifier} 的绑定传入了 context，但实例没有声明 context",
                        "在实例上声明 context.c_type/header；每实例使用独立静态对象",
                        "context-missing",
                        node_id=identifier,
                    )
                    valid = False
                elif seen_context:
                    self.error(
                        EFW0211,
                        f"{phase} 绑定重复传入 context",
                        "同一个绑定最多映射一次 context 参数",
                        "context-duplicate",
                        node_id=identifier,
                    )
                    valid = False
                else:
                    seen_context = True
        returns = binding["returns"]
        kind = returns["kind"]
        if phase != "run" and kind == "value":
            self.error(
                EFW0211,
                f"{phase} 绑定不能返回数据值",
                "init/stop 只允许 void 或 status 返回",
                "lifecycle-value-return",
                node_id=identifier,
            )
            valid = False
        allowed = contract.run_returns if contract is not None else ("void", "value", "status")
        if kind not in allowed:
            self.error(
                EFW0211,
                f"{phase} 返回方式 {kind} 不被该组件允许",
                "按注册表 binding_contract 选择返回方式",
                "returns-not-allowed",
                node_id=identifier,
            )
            valid = False
        if kind == "value":
            port = outputs.get(returns.get("port"))
            if port is None or port["channel"] != DATA:
                self.error(
                    EFW0211,
                    f"返回值端口 {returns.get('port')} 不是 data 输出",
                    "returns.port 必须是实例的 data 输出端口",
                    "returns-port-invalid",
                    node_id=identifier,
                    port=returns.get("port"),
                )
                valid = False
        return valid

    # ---- 模块投影 ---------------------------------------------------------
    def _project_modules(self) -> None:
        for module in self.module_ids():
            node = self.nodes.get(module)
            if node is None:
                continue
            for child in sorted(self.sources):
                component = self.sources[child]
                if component.get("parent") != module:
                    continue
                type_id = component.get("type")
                props = component.get("props")
                topic_id = props.get("topic_ref") if isinstance(props, Mapping) else None
                if not isinstance(topic_id, str) or not topic_id:
                    topic_id = None
                if type_id == "event.publisher":
                    payload_type = self._payload_type(type_id, self.nodes.get(child, {}).get("props", {}))
                    node["outputs"].append(
                        self._projection(f"publish_{child}", EVENT, "void", child, topic_id)
                    )
                    if payload_type != "void":
                        node["outputs"].append(
                            self._projection(f"publish_{child}_payload", DATA, payload_type, child, topic_id)
                        )
                elif type_id == "event.subscriber":
                    payload_type = self._payload_type(type_id, self.nodes.get(child, {}).get("props", {}))
                    node["inputs"].append(
                        self._projection(f"subscribe_{child}", EVENT, "void", child, topic_id)
                    )
                    if payload_type != "void":
                        node["inputs"].append(
                            self._projection(f"subscribe_{child}_payload", DATA, payload_type, child, topic_id)
                        )
            self.inputs[module] = {port["name"]: port for port in node["inputs"]}
            self.outputs[module] = {port["name"]: port for port in node["outputs"]}

    @staticmethod
    def _projection(name: str, channel: str, value_type: str, label: str, topic_id: str | None) -> dict:
        payload = {
            "name": name,
            "label": f"{label}",
            "channel": channel,
            "value_type": value_type,
            "required": False,
        }
        if topic_id:
            payload["topic_id"] = topic_id
        return payload

    # ---- 连线 -------------------------------------------------------------
    def _validate_links(self) -> None:
        links = self.model.get("links")
        if not isinstance(links, list):
            return
        seen: set[tuple] = set()
        incoming: dict[tuple[str, str], list[str]] = {}
        link_ids: set[str] = set()
        for index, link in enumerate(links):
            if not isinstance(link, Mapping):
                continue
            pointer = f"/links/{index}"
            link_id = link.get("id")
            if not isinstance(link_id, str):
                continue
            if link_id in link_ids:
                self.error(
                    EFW0103,
                    f"连线 ID 重复：{link_id}",
                    "连线 ID 必须唯一，诊断与产物都依赖它",
                    "duplicate-link-id",
                    link_id=link_id,
                    pointer=pointer,
                )
                continue
            link_ids.add(link_id)
            source_ref = link.get("from") or {}
            target_ref = link.get("to") or {}
            source_node = source_ref.get("node")
            target_node = target_ref.get("node")
            source_port = self.outputs.get(source_node, {}).get(source_ref.get("port")) if isinstance(source_node, str) else None
            target_port = self.inputs.get(target_node, {}).get(target_ref.get("port")) if isinstance(target_node, str) else None
            if source_port is None:
                self.error(
                    EFW0300,
                    f"连线起点 {source_node}.{source_ref.get('port')} 不是输出端口",
                    "连线必须从已解析的输出端口出发",
                    "from-not-output",
                    link_id=link_id,
                    pointer=pointer,
                )
                continue
            if target_port is None:
                self.error(
                    EFW0300,
                    f"连线终点 {target_node}.{target_ref.get('port')} 不是输入端口",
                    "连线必须落在已解析的输入端口",
                    "to-not-input",
                    link_id=link_id,
                    pointer=pointer,
                )
                continue
            channel = link.get("channel")
            if source_port["channel"] != channel or target_port["channel"] != channel:
                self.error(
                    EFW0300,
                    "连线通道与端口通道不一致",
                    "event 与 data 不可互连；按端口声明的 channel 建边",
                    "channel-mismatch",
                    link_id=link_id,
                    pointer=pointer,
                )
                continue
            if link.get("kind") == "transition":
                self._validate_transition(link, source_node, target_node, link_id, pointer)
            elif not self._same_scope(source_node, target_node, source_port, target_port, link_id, pointer):
                continue
            key = (source_node, source_ref.get("port"), target_node, target_ref.get("port"), channel)
            if key in seen:
                self.error(
                    EFW0302,
                    "重复连线",
                    "同一对端口只保留一条连线",
                    "duplicate-link",
                    link_id=link_id,
                    pointer=pointer,
                )
                continue
            seen.add(key)
            if channel == DATA and source_port["value_type"] != target_port["value_type"]:
                self.error(
                    EFW0301,
                    f"类型不匹配：{source_port['value_type']} → {target_port['value_type']}",
                    "需要转换时显式放置 math.convert 节点；首版禁止隐式截断",
                    "type-mismatch",
                    link_id=link_id,
                    pointer=pointer,
                )
                continue
            incoming.setdefault((target_node, target_ref.get("port")), []).append(link_id)
            if channel == DATA:
                self.consumers.setdefault((source_node, source_ref.get("port")), []).append(link_id)
            self.links.append(link)
        for (node_id, port), ids in sorted(incoming.items()):
            port = self.inputs.get(node_id, {}).get(port)
            if port is None or len(ids) < 2:
                continue
            transition = any(
                link.get("kind") == "transition"
                for link in self.links
                if link.get("id") in ids
            )
            if transition and node_id in self.sources and self.sources[node_id].get("type") == "state.state":
                continue
            self.error(
                EFW0302,
                f"{node_id}.{port['name']} 存在多条入边（fan-in）",
                "data/event 输入只允许一个来源；需要合并时使用显式节点",
                "data-fan-in" if port["channel"] == DATA else "event-fan-in",
                link_id=ids[0],
                node_id=node_id,
                port=port["name"],
            )

    def _validate_transition(self, link, source_node, target_node, link_id, pointer) -> None:
        source_parent = self.sources.get(source_node, {}).get("parent")
        target_parent = self.sources.get(target_node, {}).get("parent")
        if source_parent is None or source_parent != target_parent:
            self.error(
                EFW0321,
                "状态迁移必须位于同一模块",
                "迁移边只连接同一状态组内的节点",
                "transition-cross-module",
                link_id=link_id,
                pointer=pointer,
            )
            return
        source_machine = self.nodes.get(source_node, {}).get("props", {}).get("machine")
        target_machine = self.nodes.get(target_node, {}).get("props", {}).get("machine")
        if not source_machine or source_machine != target_machine:
            self.error(
                EFW0321,
                "状态迁移两端不属于同一状态组",
                "迁移边两端的 machine 必须同名且非空",
                "transition-machine-mismatch",
                link_id=link_id,
                pointer=pointer,
            )

    def _same_scope(
        self, source_node, target_node, source_port, target_port, link_id, pointer
    ) -> bool:
        source_parent = self.sources.get(source_node, {}).get("parent")
        target_parent = self.sources.get(target_node, {}).get("parent")
        if source_parent is None and target_parent is None:
            if self._allowed_root_pair(source_node, source_port, target_node, target_port):
                return True
        elif source_parent == target_parent:
            return True
        self.error(
            EFW0310,
            "跨模块/跨层级直接连接",
            "模块之间只能经 event.topic 通信；普通连线必须在同一 parent 内",
            "cross-scope-link",
            link_id=link_id,
            pointer=pointer,
        )
        return False

    def _allowed_root_pair(self, source_node, source_port, target_node, target_port) -> bool:
        source_type = self.nodes.get(source_node, {}).get("type")
        target_type = self.nodes.get(target_node, {}).get("type")
        if source_type == "module" and target_type == "event.topic":
            return source_port["name"].startswith("publish_") and target_port["name"] in ("pub", "payload")
        if source_type == "event.topic" and target_type == "module":
            return target_port["name"].startswith("subscribe_") and source_port["name"] in ("sub", "payload")
        return False

    # ---- 任务 -------------------------------------------------------------
    def _assign_tasks(self) -> None:
        tick_ms = self.model.get("tick_ms")
        tick_ms = tick_ms if isinstance(tick_ms, int) and not isinstance(tick_ms, bool) else 1
        for module in self.module_ids():
            ticks = self._children(module, "task.tick")
            inits = self._children(module, "task.init")
            if len(ticks) > 1:
                self.error(
                    EFW0322,
                    f"模块 {module} 有多个 task.tick",
                    "一个模块最多一个周期任务根；需要独立周期时拆模块",
                    "multiple-tick",
                    node_id=module,
                )
            if len(inits) > 1:
                self.error(
                    EFW0322,
                    f"模块 {module} 有多个 task.init",
                    "一个模块最多一个初始化入口",
                    "multiple-init",
                    node_id=module,
                )
            if ticks:
                tick = ticks[0]
                config = self._task_config(module, tick, tick_ms)
                task_id = f"task/{module}/{tick}"
                self._claim(self._reachable(tick, module), task_id, module)
                self.tasks.append(
                    {
                        "id": task_id,
                        "module": module,
                        "config": config,
                        "owned_nodes": sorted(
                            key for key, owner in self.owners.items() if owner == task_id
                        ),
                    }
                )
            for init in inits:
                task_id = f"init/{module}/{init}"
                self._claim(self._reachable(init, module), task_id, module)

    def _children(self, module: str, type_id: str) -> list[str]:
        return [
            key
            for key in sorted(self.sources)
            if self.sources[key].get("type") == type_id and self.sources[key].get("parent") == module
        ]

    def _task_config(self, module: str, tick: str, tick_ms: int) -> dict:
        props = self.nodes.get(tick, {}).get("props", {})
        period = props.get("period_ms", 10)
        deadline = props.get("deadline_ms", period)
        budget = props.get("budget_us", period * 1000)
        if period % tick_ms != 0:
            self.error(
                EFW0322,
                f"{tick} 的 period_ms={period} 不是 tick_ms={tick_ms} 的整数倍",
                "周期必须是调度节拍的整数倍",
                "period-not-multiple",
                node_id=tick,
            )
        if budget > deadline * 1000:
            self.error(
                EFW0330,
                f"{tick} 的时间预算 {budget}us 超过截止期 {deadline}ms",
                "缩小 budget_us 或放宽 deadline_ms",
                "budget-overrun",
                node_id=tick,
            )
        return {
            "period_ms": period,
            "deadline_ms": deadline,
            "budget_us": budget,
            "criticality": props.get("criticality", "normal"),
            "overrun_policy": props.get("overrun_policy", "record"),
            "callback_failure_policy": props.get("callback_failure_policy", "record"),
        }

    def _reachable(self, root: str, module: str) -> set[str]:
        visited = {root}
        queue = [root]
        while queue:
            current = queue.pop()
            for link in self.links:
                if link.get("kind") == "transition":
                    continue
                if link.get("from", {}).get("node") != current:
                    continue
                if link.get("channel") == DATA and link.get("read") == "previous":
                    continue
                target = link.get("to", {}).get("node")
                if not isinstance(target, str) or target in visited:
                    continue
                if self.sources.get(target, {}).get("parent") != module:
                    continue
                visited.add(target)
                queue.append(target)
        return visited

    def _claim(self, nodes: set[str], task_id: str, module: str) -> None:
        for node_id in sorted(nodes):
            owner = self.owners.get(node_id)
            if owner is not None and owner != task_id:
                self.error(
                    EFW0322,
                    f"节点 {node_id} 同时属于 {owner} 与 {task_id}",
                    "每个可执行节点只能有一个 init/tick 所有者；拆开执行链",
                    "multi-task-owner",
                    node_id=node_id,
                )
                continue
            self.owners[node_id] = task_id
            node = self.nodes.get(node_id)
            if node is not None:
                node["task_id"] = task_id

    # ---- 槽位 -------------------------------------------------------------
    def _build_slots(self) -> None:
        overrides: dict[tuple[str, str], Mapping] = {}
        entries = self.model.get("slots")
        if isinstance(entries, list):
            for index, entry in enumerate(entries):
                pointer = f"/slots/{index}"
                if not isinstance(entry, Mapping):
                    continue
                owner = entry.get("owner") or {}
                node_id = owner.get("node")
                port_name = owner.get("port")
                port = self.outputs.get(node_id, {}).get(port_name) if isinstance(node_id, str) else None
                if port is None or port["channel"] != DATA:
                    self.error(
                        EFW0300,
                        "槽位覆盖指向的 data 输出不存在",
                        "owner 必须是实例上的 data 输出端口",
                        "slot-owner-missing",
                        node_id=node_id if isinstance(node_id, str) else None,
                        pointer=pointer,
                    )
                    continue
                if (node_id, port_name) in overrides:
                    self.error(
                        EFW0103,
                        "同一输出端口声明了多个槽位覆盖",
                        "每个输出端口最多一个槽位覆盖",
                        "duplicate-slot-override",
                        node_id=node_id,
                        pointer=pointer,
                    )
                    continue
                overrides[(node_id, port_name)] = entry
        used: set[tuple[str, str]] = set()
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            if "parent" not in node:
                continue
            for port in node["outputs"]:
                if port["channel"] != DATA:
                    continue
                key = (node_id, port["name"])
                slot_id = f"slot/{node_id}/{port['name']}"
                port["slot_id"] = slot_id
                override = overrides.get(key)
                initial = override.get("initial") if override else None
                if override and initial is not None:
                    self._check_initial(node_id, port, initial)
                used.add(key)
                self.slots[key] = {
                    "id": slot_id,
                    "owner": {"node": node_id, "port": port["name"]},
                    "module": node["parent"],
                    "value_type": port["value_type"],
                    "name": (override or {}).get("name", port["name"]),
                    "initial": initial,
                    "observable": bool((override or {}).get("observable", True)),
                    "writable": False,
                    "storage": "static",
                    "consumers": sorted(set(self.consumers.get(key, []))),
                }
        for key, entry in overrides.items():
            if key in used:
                continue
            self.error(
                EFW0300,
                f"槽位覆盖不属于任何模块内输出：{key[0]}.{key[1]}",
                "只有模块内部的 data 输出才有独立槽位",
                "slot-outside-module",
                node_id=key[0],
            )

    def _check_initial(self, node_id: str, port: dict, value: object) -> None:
        value_type = port["value_type"]
        if value_type.startswith("record:"):
            reason, message = "slot-initial-record", "record 槽位不支持初始字面量"
        elif isinstance(value, bool):
            if value_type == "bool":
                return
            reason, message = "slot-initial-type", f"初始值类型与 {value_type} 不符"
        elif isinstance(value, (int, float)):
            if value_type in NUMERIC_TYPES:
                return
            reason, message = "slot-initial-type", f"初始值类型与 {value_type} 不符"
        else:
            reason, message = "slot-initial-type", "初始值必须是数字或布尔值"
        self.error(
            EFW0301,
            message,
            "槽位初始值必须与输出端口类型一致",
            reason,
            node_id=node_id,
            port=port["name"],
        )

    # ---- 记录与上下文 -----------------------------------------------------
    def _record_ids(self) -> set[str]:
        types = self.model.get("types")
        if not isinstance(types, list):
            return set()
        return {
            entry["id"]
            for entry in types
            if isinstance(entry, Mapping) and isinstance(entry.get("id"), str)
        }

    def _check_records(self) -> None:
        known = self._record_ids()
        for node_id in sorted(self.nodes):
            for port in self.nodes[node_id]["inputs"] + self.nodes[node_id]["outputs"]:
                value_type = port["value_type"]
                if not isinstance(value_type, str) or not value_type.startswith("record:"):
                    continue
                if value_type.split(":", 1)[1] not in known:
                    self.error(
                        EFW0301,
                        f"未声明的记录类型：{value_type}",
                        "在 types[] 中声明 id/c_type/header",
                        "unknown-record",
                        node_id=node_id,
                        port=port["name"],
                    )

    def _build_bindings(self) -> tuple[dict, ...]:
        if self.source_index is None:
            return ()
        entries: list[dict] = []
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            definition = self.definitions[node_id]
            provider = binding_provider_for_kind(definition.execution_kind)
            if provider is None or node["binding_status"] not in ("valid", "invalid", "missing"):
                continue
            raw_bindings = self._effective_bindings(definition, self.sources[node_id])
            for phase in ("init", "run", "stop"):
                binding = raw_bindings.get(phase)
                if not isinstance(binding, Mapping):
                    continue
                function = binding.get("function")
                fact = self.source_index.find_definition(function) if isinstance(function, str) else None
                if fact is None:
                    self.error(
                        EFW0210,
                        f"绑定函数 {function} 没有 verified 定义",
                        "在源码中提供唯一且可证明的 C 定义；仅有发现级匹配时不能生成",
                        "function-not-found",
                        node_id=node_id,
                    )
                    continue
                if provider.requires_declared_sources(self.nodes[node_id]):
                    execution = definition.execution
                    declared_sources = (
                        execution.get("sources")
                        if isinstance(execution, Mapping)
                        else None
                    )
                    if isinstance(declared_sources, list) and fact.path not in declared_sources:
                        self.error(
                            EFW0210,
                            f"绑定函数 {function} 不在组件声明的 project_c 源文件中",
                            "让 execution.sources 包含该函数的 verified 定义所在 .c 文件",
                            "function-source-mismatch",
                            node_id=node_id,
                        )
                        continue
                signature = {"return_type": fact.return_type, "params": list(fact.params)}
                entries.append(
                    {
                        "node_id": node_id,
                        "phase": phase,
                        "binding": {
                            "function": function,
                            "args": [dict(item) for item in binding.get("args") or ()],
                            "returns": dict(binding.get("returns") or {"kind": "void"}),
                        },
                        "signature": signature,
                        "signature_hash": digest(signature),
                        "headers": [],
                    }
                )
        return tuple(entries)

    def _build_records(self) -> tuple[dict, ...]:
        records: dict[str, dict] = {}
        types = self.model.get("types")
        if not isinstance(types, list):
            return ()
        for entry in types:
            if not isinstance(entry, Mapping):
                continue
            identifier = entry.get("id")
            if not isinstance(identifier, str) or identifier in records:
                continue
            c_type = entry.get("c_type", "")
            header = entry.get("header", "")
            records[identifier] = {
                "id": identifier,
                "c_type": c_type,
                "header": header,
                "fields": [],
                "signature_hash": digest({"c_type": c_type, "header": header, "fields": []}),
            }
        return tuple(records[key] for key in sorted(records))

    def _build_contexts(self) -> tuple[dict, ...]:
        contexts: list[dict] = []
        for node_id in sorted(self.nodes):
            component = self.sources.get(node_id, {})
            context = component.get("context")
            if not isinstance(context, Mapping):
                continue
            definition = self.definitions.get(node_id)
            provider = binding_provider_for_kind(definition.execution_kind) if definition else None
            contract = definition.binding_contract if definition else None
            if provider is None:
                self.error(
                    EFW0211,
                    f"节点 {node_id} 的类型不接受 context",
                    "只有绑定 Provider（adapter/preset/project_c）可以声明实例 context",
                    "context-not-allowed",
                    node_id=node_id,
                )
            elif contract is None or not contract.context_allowed:
                self.error(
                    EFW0211,
                    f"{definition.id} 不接受 context",
                    "该组件契约不开放上下文；改用 prop 传参",
                    "context-not-allowed",
                    node_id=node_id,
                )
            c_type = context.get("c_type")
            header = context.get("header")
            if not isinstance(c_type, str) or not c_type or not isinstance(header, str) or not header:
                self.error(
                    EFW0101,
                    f"节点 {node_id} 的 context 缺少 c_type/header",
                    "声明 C 类型名与项目内头文件路径",
                    "context-invalid",
                    node_id=node_id,
                )
            initial = context.get("initial")
            record = self._context_record(c_type)
            fields = [
                {"name": item.name, "c_type": item.type, "value_type": item.value_type}
                for item in (record.fields if record is not None else ())
            ]
            normalized: dict[str, object] = {}
            if isinstance(initial, Mapping) and initial:
                if record is None:
                    self.error(
                        EFW0211,
                        f"节点 {node_id} 的 context.initial 没有可用的字段事实",
                        "补齐上下文头文件并让源码索引 verified；或删除 initial 使用零初始化",
                        "context-initial-unverified",
                        node_id=node_id,
                    )
                else:
                    declared = {item.name: item for item in record.fields}
                    for name, value in initial.items():
                        field = declared.get(name)
                        if field is None:
                            self.error(
                                EFW0211,
                                f"节点 {node_id} 的 context 字段不存在：{name}",
                                f"{record.name} 没有该字段；按头文件定义修正 initial",
                                "context-initial-field",
                                node_id=node_id,
                            )
                            continue
                        problem = _initial_problem(field.value_type, value)
                        if problem is not None:
                            self.error(
                                EFW0211,
                                f"节点 {node_id} 的 context 初值无效：{name}（{problem[1]}）",
                                "context.initial 只接受与字段标量类型匹配的常量",
                                problem[0],
                                node_id=node_id,
                            )
                            continue
                        normalized[str(name)] = value
            contexts.append(
                {
                    "node_id": node_id,
                    "c_type": c_type if isinstance(c_type, str) else "",
                    "header": header if isinstance(header, str) else "",
                    "fields": fields,
                    "initial": normalized,
                }
            )
        return tuple(contexts)

    def _context_record(self, c_type: object):
        if self.source_index is None or not isinstance(c_type, str) or not c_type.strip():
            return None
        name = c_type.strip()
        if name.startswith("struct "):
            name = name[7:].strip()
        finder = getattr(self.source_index, "find_record", None)
        return finder(name) if callable(finder) else None

    # ---- 话题 -------------------------------------------------------------
    def _build_topics(self) -> tuple[dict, ...]:
        topics: list[dict] = []
        names: dict[str, str] = {}
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            if node["type"] != "event.topic":
                continue
            props = node["props"]
            raw_props = self.sources.get(node_id, {}).get("props")
            raw_props = raw_props if isinstance(raw_props, Mapping) else {}
            name = props.get("name", "")
            payload_type = props.get("payload_type", "void")
            mode = props.get("mode", "latest")
            publishers: set[str] = set()
            subscribers: set[str] = set()
            for key, component in self.sources.items():
                type_id = component.get("type")
                if type_id not in ("event.publisher", "event.subscriber"):
                    continue
                if component.get("props", {}).get("topic_ref") != node_id:
                    continue
                parent = component.get("parent")
                if not isinstance(parent, str):
                    continue
                if type_id == "event.publisher":
                    publishers.add(parent)
                else:
                    subscribers.add(parent)
                self._check_payload_agreement(key, payload_type)
            if not isinstance(name, str) or not name:
                self.error(
                    EFW0311,
                    f"话题节点 {node_id} 缺少 name",
                    "话题名用于展示与观测，必须显式填写",
                    "topic-name-missing",
                    node_id=node_id,
                )
                continue
            if name in names:
                self.error(
                    EFW0311,
                    f"话题名 {name} 与 {names[name]} 重复",
                    "话题名必须全项目唯一；改用不同名称区分数据流",
                    "duplicate-topic-name",
                    node_id=node_id,
                )
                continue
            names[name] = node_id
            if len(publishers) != 1:
                self.error(
                    EFW0311,
                    f"话题 {node_id} 需要且只能有一个发布模块（当前 {len(publishers)} 个）",
                    "首版不支持多发布者；拆分为多个话题",
                    "topic-publisher-count",
                    node_id=node_id,
                )
                continue
            if mode == "latest":
                if "queue_depth" in raw_props or "overflow" in raw_props:
                    self.error(
                        EFW0311,
                        f"latest 话题 {node_id} 不接受 queue_depth/overflow",
                        "latest 只保留最新值；删除队列配置或改用 queue 模式",
                        "latest-mode-props",
                        node_id=node_id,
                    )
            elif len(subscribers) != 1:
                self.error(
                    EFW0340,
                    f"queue 话题 {node_id} 需要且只能有一个订阅模块（当前 {len(subscribers)} 个）",
                    "首版 queue 是单消费者 SPSC；广播需求请拆成多个 topic",
                    "queue-subscriber-count",
                    node_id=node_id,
                )
                continue
            capacity = 1 if mode != "queue" else int(props.get("queue_depth", 1))
            hooks = self._resolve_topic_hooks(node_id, payload_type)
            topics.append(
                {
                    "id": node_id,
                    "name": name,
                    "mode": mode,
                    "payload_type": payload_type,
                    "publisher": sorted(publishers)[0],
                    "subscribers": sorted(subscribers),
                    "capacity": capacity,
                    "overflow": None if mode != "queue" else props.get("overflow", "drop_newest"),
                    "hooks": hooks,
                }
            )
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            if node["type"] not in ("event.publisher", "event.subscriber"):
                continue
            topic_ref = node["props"].get("topic_ref", "")
            if not isinstance(topic_ref, str) or not topic_ref:
                self.error(
                    EFW0311,
                    f"{node_id} 未引用话题节点",
                    "publisher/subscriber 必须用 props.topic_ref 指向同文件的 event.topic",
                    "topic-ref-missing",
                    node_id=node_id,
                )
            elif topic_ref not in self.nodes or self.nodes[topic_ref]["type"] != "event.topic":
                self.error(
                    EFW0311,
                    f"{node_id} 引用了不存在的话题 {topic_ref}",
                    "topic_ref 必须指向 event.topic 节点 ID",
                    "topic-ref-unknown",
                    node_id=node_id,
                )
        self._check_topic_routes(topics)
        return tuple(topics)

    def _resolve_topic_hooks(self, node_id: str, payload_type: object) -> dict | None:
        """验证 record topic 的 publish/subscribe 转换函数与 context accessor。"""
        raw = self.sources.get(node_id, {}).get("hooks")
        if raw is None:
            return None
        if not isinstance(raw, Mapping):
            self.error(EFW0101, f"话题 {node_id} 的 hooks 必须是对象", "按 hooks 契约填写", "hook-invalid", node_id=node_id)
            return None
        if not isinstance(payload_type, str) or not payload_type.startswith("record:"):
            self.error(
                EFW0301,
                f"话题 {node_id} 的 hooks 只适用于 record 载荷",
                "把 payload_type 改为 record:<id>，或删除 hooks",
                "hook-requires-record",
                node_id=node_id,
            )
            return None
        record_id = payload_type.split(":", 1)[1]
        record_c_type = self._record_c_type(record_id)
        if not isinstance(record_c_type, str):
            return None
        context = raw.get("context")
        if not isinstance(context, Mapping):
            self.error(
                EFW0101,
                f"话题 {node_id} 的 hooks 缺少 context",
                "声明 c_type/header/accessor",
                "hook-context-missing",
                node_id=node_id,
            )
            return None
        c_type = context.get("c_type")
        header = context.get("header")
        accessor = context.get("accessor")
        if not all(isinstance(item, str) and item for item in (c_type, header, accessor)):
            self.error(
                EFW0101,
                f"话题 {node_id} 的 hook context 不完整",
                "c_type/header/accessor 都必须是非空字符串",
                "hook-context-invalid",
                node_id=node_id,
            )
            return None
        if self.source_index is None:
            self.error(
                EFW0210,
                f"话题 {node_id} 的 hooks 无法验证",
                "解析 hooks 需要源码索引；没有 verified 事实时不能生成",
                "hook-requires-index",
                node_id=node_id,
            )
            return None

        context_entry = self._verify_accessor(node_id, c_type, header, accessor)
        publish = self._verify_hook(node_id, "publish", raw.get("publish"), record_c_type, c_type)
        subscribe = self._verify_hook(node_id, "subscribe", raw.get("subscribe"), record_c_type, c_type)
        if context_entry is None:
            return None
        return {"publish": publish, "subscribe": subscribe, "context": context_entry}

    def _verify_accessor(self, node_id: str, c_type: str, header: str, accessor: str) -> dict | None:
        fact = self.source_index.find_definition(accessor)
        if fact is None:
            self.error(
                EFW0210,
                f"话题 {node_id} 的 context accessor {accessor} 没有 verified 定义",
                "在源码中提供唯一可解析的定义；条件编译歧义不能生成",
                "context-accessor-not-found",
                node_id=node_id,
            )
            return None
        expected = _normalize_c_type(f"{c_type} *")
        actual = _normalize_c_type(fact.return_type)
        if actual != expected or fact.params:
            self.error(
                EFW0211,
                f"context accessor {accessor} 的签名不匹配：{fact.return_type}({', '.join(fact.params)})",
                f"要求 {c_type} *{accessor}(void)",
                "context-accessor-signature",
                node_id=node_id,
            )
            return None
        signature = {"return_type": fact.return_type, "params": []}
        return {
            "c_type": c_type,
            "header": header,
            "accessor": accessor,
            "signature_hash": digest(signature),
        }

    def _verify_hook(
        self, node_id: str, phase: str, function: object, record_c_type: str, context_c_type: str
    ) -> dict | None:
        if not isinstance(function, str) or not function:
            return None
        fact = self.source_index.find_definition(function)
        if fact is None:
            self.error(
                EFW0210,
                f"话题 {node_id} 的 {phase} 转换函数 {function} 没有 verified 定义",
                "在源码中提供唯一可解析的定义；条件编译歧义不能生成",
                "hook-function-not-found",
                node_id=node_id,
            )
            return None
        expected = [
            _normalize_c_type(f"{record_c_type} *"),
            _normalize_c_type(f"{context_c_type} *"),
        ]
        actual = [_normalize_c_type(item) for item in fact.params]
        if _normalize_c_type(fact.return_type) != "void" or actual != expected:
            self.error(
                EFW0211,
                f"{phase} 转换函数 {function} 的签名不匹配：{fact.return_type}({', '.join(fact.params)})",
                f"要求 void {function}({record_c_type} *, const {context_c_type} *)",
                "hook-signature",
                node_id=node_id,
            )
            return None
        signature = {"return_type": fact.return_type, "params": list(fact.params)}
        return {
            "function": function,
            "signature": signature,
            "signature_hash": digest(signature),
        }

    def _record_c_type(self, record_id: str) -> str | None:
        types = self.model.get("types")
        if not isinstance(types, list):
            return None
        for entry in types:
            if isinstance(entry, Mapping) and entry.get("id") == record_id:
                c_type = entry.get("c_type")
                if isinstance(c_type, str) and c_type:
                    return c_type
        return None

    def _check_payload_agreement(self, node_id: str, topic_payload: object) -> None:
        raw_props = self.sources.get(node_id, {}).get("props")
        if not isinstance(raw_props, Mapping) or "payload_type" not in raw_props:
            return
        payload = raw_props.get("payload_type")
        if payload != topic_payload:
            self.error(
                EFW0311,
                f"{node_id} 的载荷类型 {payload} 与话题 {topic_payload} 不一致",
                "载荷类型由 topic_ref 唯一解析；删除实例上的重复配置或保持一致",
                "topic-payload-mismatch",
                node_id=node_id,
            )

    def _root_link_key(self, link: Mapping[str, object]) -> tuple | None:
        source = link.get("from") or {}
        target = link.get("to") or {}
        source_type = self.nodes.get(source.get("node"), {}).get("type")
        target_type = self.nodes.get(target.get("node"), {}).get("type")
        if source_type not in ROOT_TYPES or target_type not in ROOT_TYPES:
            return None
        return (
            source.get("node"),
            source.get("port"),
            target.get("node"),
            target.get("port"),
            link.get("channel"),
        )

    def _check_topic_routes(self, topics: list[dict]) -> None:
        """根图路由必须与 topic_ref 一一对应，不能有孤立或错误话题的路由。"""
        actual_by_topic: dict[str, set[tuple]] = {}
        for link in self.links:
            key = self._root_link_key(link)
            if key is None:
                continue
            for node_id in (key[0], key[2]):
                if node_id in {topic["id"] for topic in topics}:
                    actual_by_topic.setdefault(node_id, set()).add(key)
        for topic in topics:
            topic_id = topic["id"]
            publish_hook = bool(topic.get("hooks") and topic["hooks"].get("publish"))
            expected: set[tuple] = set()
            for node_id in sorted(self.nodes):
                node = self.nodes[node_id]
                if node.get("props", {}).get("topic_ref") != topic_id:
                    continue
                parent = node.get("parent")
                if not isinstance(parent, str):
                    continue
                if node["type"] == "event.publisher":
                    expected.add((parent, f"publish_{node_id}", topic_id, "pub", EVENT))
                    if topic["payload_type"] != "void" and not publish_hook:
                        expected.add(
                            (parent, f"publish_{node_id}_payload", topic_id, "payload", DATA)
                        )
                elif node["type"] == "event.subscriber":
                    expected.add((topic_id, "sub", parent, f"subscribe_{node_id}", EVENT))
                    if topic["payload_type"] != "void":
                        expected.add(
                            (topic_id, "payload", parent, f"subscribe_{node_id}_payload", DATA)
                        )
            actual = actual_by_topic.get(topic_id, set())
            if publish_hook:
                # 数据由转换函数写入 topic 存储，publisher payload 投影不再必需。
                actual = {
                    key
                    for key in actual
                    if not (key[1].startswith("publish_") and key[1].endswith("_payload"))
                }
            if actual == expected:
                continue
            missing = sorted(expected - actual)
            extra = sorted(actual - expected)
            self.error(
                EFW0311,
                f"话题 {topic_id} 的根图路由与 topic_ref 不一致（缺 {len(missing)} 条，多 {len(extra)} 条）",
                "每个 publisher/subscriber 必须恰好连接自己的 topic；删除孤立或重复路由",
                "topic-route-mismatch",
                node_id=topic_id,
            )

    def _check_topic_runtime(self) -> None:
        """topic 节点只能属于周期任务，且 subscriber.poll 必须直接由 tick 驱动。"""
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            if node["type"] not in ("event.publisher", "event.subscriber"):
                continue
            task_id = node.get("task_id")
            if isinstance(task_id, str) and task_id.startswith("init/"):
                self.error(
                    EFW0322,
                    f"{node_id} 不能属于初始化任务",
                    "topic 读写要求 RUNNING；启动数据请用槽位初值或 init 输出",
                    "topic-in-init",
                    node_id=node_id,
                )
            if node["type"] != "event.subscriber":
                continue
            module = node.get("parent")
            ticks = self._children(module, "task.tick") if isinstance(module, str) else []
            sources = [
                link.get("from") or {}
                for link in self.links
                if (link.get("to") or {}).get("node") == node_id
                and (link.get("to") or {}).get("port") == "poll"
                and link.get("channel") == EVENT
            ]
            expected = (ticks[0], "tick") if ticks else None
            if len(sources) != 1 or (sources[0].get("node"), sources[0].get("port")) != expected:
                self.error(
                    EFW0303,
                    f"{node_id}.poll 必须直接连接到所属 task.tick.tick",
                    "poll 由 release 快照阶段确定；不能挂在条件分支或其他节点后",
                    "subscriber-poll-not-tick",
                    node_id=node_id,
                )


    def _validate_state_groups(self) -> None:
        groups: dict[tuple[str, str], dict[str, list[str]]] = {}
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            if node["type"] not in STATE_TYPES:
                continue
            module = node.get("parent")
            if not isinstance(module, str):
                continue
            machine = node["props"].get("machine", "")
            if not isinstance(machine, str) or not machine:
                self.error(
                    EFW0321,
                    f"状态节点 {node_id} 缺少 machine",
                    "同组状态与分支必须声明相同的状态组名",
                    "machine-missing",
                    node_id=node_id,
                )
                continue
            if not _ID_RE.match(machine):
                self.error(
                    EFW0321,
                    f"状态组名 {machine} 不合法",
                    "状态组名以小写字母开头，只含小写字母、数字和下划线",
                    "machine-invalid",
                    node_id=node_id,
                )
                continue
            group = groups.setdefault((module, machine), {"states": [], "branches": []})
            group["states" if node["type"] == "state.state" else "branches"].append(node_id)

        for (module, machine), group in sorted(groups.items()):
            states = sorted(group["states"])
            branches = sorted(group["branches"])
            if not states:
                self.error(
                    EFW0321,
                    f"状态组 {module}/{machine} 没有 state.state",
                    "每个状态组至少需要一个状态节点",
                    "state-missing",
                    node_id=branches[0] if branches else module,
                )
                continue
            initial = [
                node_id for node_id in states if self.nodes[node_id]["props"].get("initial") is True
            ]
            if len(initial) != 1:
                self.error(
                    EFW0321,
                    f"状态组 {module}/{machine} 必须且只能有一个初始状态",
                    "把一个 state.state 的 initial 设为 true，其余保持 false",
                    "initial-count",
                    node_id=states[0],
                )
            if not self._children(module, "task.tick"):
                self.error(
                    EFW0321,
                    f"状态组 {module}/{machine} 所在模块没有 task.tick",
                    "状态机每个 release 执行一次，必须归属周期任务",
                    "machine-without-tick",
                    node_id=states[0],
                )
            outgoing: dict[tuple[str, str], list[Mapping]] = {}
            incoming: dict[tuple[str, str], list[Mapping]] = {}
            for link in self.links:
                if link.get("kind") != "transition":
                    continue
                source = link.get("from") or {}
                target = link.get("to") or {}
                if source.get("node") not in states + branches:
                    continue
                outgoing.setdefault((source.get("node"), source.get("port")), []).append(link)
                incoming.setdefault((target.get("node"), target.get("port")), []).append(link)
            for state in states:
                routes = outgoing.get((state, "run"), [])
                if len(routes) > 1:
                    self.error(
                        EFW0321,
                        f"状态 {state}.run 有多个下游",
                        "用一个 state.branch 汇总条件，不要让 run 直接分叉",
                        "state-run-fanout",
                        node_id=state,
                    )
                for link in routes:
                    target = link.get("to") or {}
                    target_type = self.nodes.get(target.get("node"), {}).get("type")
                    if not (
                        (target_type == "state.state" and target.get("port") == "enter")
                        or (target_type == "state.branch" and target.get("port") == "in")
                    ):
                        self.error(
                            EFW0321,
                            f"{state}.run 只能连接 state.enter 或 branch.in",
                            "中间分支用 state.branch 表示",
                            "state-run-target",
                            link_id=link.get("id"),
                            node_id=state,
                        )
            for branch in branches:
                inputs = incoming.get((branch, "in"), [])
                if len(inputs) != 1:
                    self.error(
                        EFW0321,
                        f"状态分支 {branch} 必须且只能接收一个 state.run",
                        "把一个状态的 run 连接到 branch.in",
                        "branch-input-count",
                        node_id=branch,
                    )
                elif (inputs[0].get("from") or {}).get("port") != "run":
                    self.error(
                        EFW0321,
                        f"{branch}.in 只能接收 state.run",
                        "分支输入必须来自状态的 run 端口",
                        "branch-input-source",
                        node_id=branch,
                    )
                props = self.nodes[branch]["props"]
                events = {}
                for port, prop in (("true", "true_event"), ("false", "false_event")):
                    value = props.get(prop, "")
                    if not isinstance(value, str) or not value:
                        events[port] = None
                        continue
                    if not _ID_RE.match(value):
                        self.error(
                            EFW0321,
                            f"{branch} 的事件名 {value} 不合法",
                            "事件名以小写字母开头，只含小写字母、数字和下划线",
                            "event-name-invalid",
                            node_id=branch,
                        )
                        continue
                    events[port] = value
                if events.get("true") is None and events.get("false") is None:
                    self.error(
                        EFW0321,
                        f"状态分支 {branch} 至少需要一个事件条件",
                        "填写 true_event 或 false_event；未填写的出口是默认路径",
                        "branch-without-event",
                        node_id=branch,
                    )
                targets: dict[str, set[str]] = {"true": set(), "false": set()}
                for port in ("true", "false"):
                    routes = outgoing.get((branch, port), [])
                    if len(routes) > 1:
                        self.error(
                            EFW0321,
                            f"{branch}.{port} 只能连接一个状态",
                            "一个分支出口只保留一条迁移",
                            "branch-fanout",
                            node_id=branch,
                        )
                    for link in routes:
                        target = link.get("to") or {}
                        target_node = target.get("node")
                        target_type = self.nodes.get(target_node, {}).get("type")
                        if target_type != "state.state" or target.get("port") != "enter":
                            self.error(
                                EFW0321,
                                f"{branch}.{port} 只能连接 state.enter",
                                "分支出口指向同一状态组内的状态",
                                "branch-target",
                                link_id=link.get("id"),
                                node_id=branch,
                            )
                            continue
                        targets[port].add(str(target_node))
                if targets["true"] & targets["false"]:
                    self.error(
                        EFW0321,
                        f"状态分支 {branch} 的 true/false 不能汇入同一状态",
                        "让两个出口连接不同状态，或删除多余路径",
                        "branch-same-target",
                        node_id=branch,
                    )
            for state in states:
                for link in incoming.get((state, "enter"), []):
                    source = link.get("from") or {}
                    source_type = self.nodes.get(source.get("node"), {}).get("type")
                    allowed = (source_type == "state.state" and source.get("port") == "run") or (
                        source_type == "state.branch" and source.get("port") in ("true", "false")
                    )
                    if not allowed:
                        self.error(
                            EFW0321,
                            f"{state}.enter 的来源不合法",
                            "进入端口只接收 state.run 或 branch.true/false",
                            "enter-source",
                            link_id=link.get("id"),
                            node_id=state,
                        )
            for link in self.links:
                if link.get("kind") != "transition" or "priority" not in link:
                    continue
                target_port = (link.get("to") or {}).get("port")
                if target_port != "enter":
                    self.error(
                        EFW0321,
                        "priority 只允许写在最终指向 state.enter 的迁移边",
                        "中间 state.run → branch.in 不接受 priority",
                        "priority-not-terminal",
                        link_id=link.get("id"),
                    )


def _editor_resolver(model: Mapping[str, object], registry: ResolvedRegistry) -> _Resolver:
    resolver = _Resolver(model, registry, CompileOptions())
    resolver._index_components()
    resolver._prepare_nodes()
    resolver._project_modules()
    return resolver


def resolve_editor(model: Mapping[str, object], registry: ResolvedRegistry) -> ResolveResult:
    resolver = _editor_resolver(model, registry)
    graph = ResolvedGraph(nodes=tuple(resolver.nodes[key] for key in sorted(resolver.nodes)))
    return ResolveResult(diagnostics=tuple(sort_diagnostics(resolver.diagnostics)), graph=graph)


def validate_editor_connection(
    model: Mapping[str, object], registry: ResolvedRegistry, candidate: Mapping[str, object]
) -> tuple[Diagnostic, ...]:
    links = model.get("links")
    existing = []
    for link in links if isinstance(links, list) else ():
        if (not isinstance(link, Mapping) or not isinstance(link.get("id"), str)
                or link.get("channel") not in (DATA, EVENT)):
            continue
        refs = (link.get("from"), link.get("to"))
        if all(isinstance(ref, Mapping) and isinstance(ref.get("node"), str)
               and isinstance(ref.get("port"), str) for ref in refs):
            existing.append(link)
    resolver = _editor_resolver({**model, "links": [*existing, candidate]}, registry)
    resolver.diagnostics.clear()
    resolver._validate_links()
    target = candidate["to"]
    return tuple(sort_diagnostics([
        item for item in resolver.diagnostics
        if item.location.link_id == candidate["id"]
        or (item.location.node_id == target["node"] and item.location.port == target["port"])
    ]))


def resolve_model(
    model: Mapping[str, object],
    registry: ResolvedRegistry,
    options: CompileOptions | None = None,
    source_index: object | None = None,
) -> ResolveResult:
    resolver = _Resolver(model, registry, options or CompileOptions(), source_index)
    graph = resolver.run()
    return ResolveResult(diagnostics=tuple(sort_diagnostics(resolver.diagnostics)), graph=graph)


def resolve(snapshot: ProjectSnapshot, options: CompileOptions | None = None) -> ResolveResult:
    if snapshot.registry is None or not isinstance(snapshot.registry, ResolvedRegistry):
        raise ValueError("ProjectSnapshot 必须携带已解析的 ResolvedRegistry")
    return resolve_model(snapshot.model, snapshot.registry, options, snapshot.source_index)


_INT_RANGES = {
    "i8": (-128, 127),
    "u8": (0, 255),
    "i16": (-32768, 32767),
    "u16": (0, 65535),
    "i32": (-2**31, 2**31 - 1),
    "u32": (0, 2**32 - 1),
}


def _initial_problem(value_type: str, value: object) -> tuple[str, str] | None:
    """返回 (reason, 说明)；None 表示该标量初值可用于生成。"""
    if value_type == "bool":
        return None if isinstance(value, bool) else ("context-initial-type", "需要布尔值")
    if value_type == "f32":
        valid = (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        )
        return None if valid else ("context-initial-type", "需要有限数值")
    limits = _INT_RANGES.get(value_type)
    if limits is not None:
        if not isinstance(value, int) or isinstance(value, bool):
            return ("context-initial-type", "需要整数")
        if not limits[0] <= value <= limits[1]:
            return ("context-initial-type", f"超出 {value_type} 范围")
        return None
    if value_type.startswith(("struct:", "union:", "record:")) or value_type in {"void", "unknown"}:
        return ("context-initial-unsupported", "只支持标量字段初值")
    return ("context-initial-type", "字段类型不受支持")
