"""组件注册表：加载、传递 extends、合并与摘要（§9、§10）。

约束：
- 注册表只描述契约，不注入可执行代码；工程组件只能引用受信任的实现 ID。
- `component_registry/**/*.json` 是唯一组件清单；结构、原语、原生、预设与
  算法节点都从这里加载，Studio 的 CLI、可视化和生成器不再维护第二份列表。
- 其余未知类型由 resolve 明确报 EFW0200，不静默降级。
- 文档顺序不决定任何结果：定义按 id 排序后参与 registry_hash。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

from efw_studio.compiler.api import (
    EFW0103,
    EFW0200,
    Diagnostic,
    DiagnosticLocation,
    sort_diagnostics,
)
from efw_studio.compiler.canonical import digest
from efw_studio.compiler.schema import validator_for

REGISTRY_ROOT = Path(__file__).resolve().parents[2] / "component_registry"
REGISTRY_VERSION = 1
REGISTRY_FILE = "component_registry"
PROJECT_REGISTRY_DIR = Path(".efw") / "components"
PROJECT_REGISTRY_FILE = ".efw/components"
PROJECT_COMPONENT_ROLE = "preset"


@dataclass(frozen=True)
class PortDefinition:
    name: str
    channel: str
    value_type: str
    label: str = ""
    description: str = ""
    required: bool = False

    def as_dict(self) -> dict[str, object]:
        payload = {
            "name": self.name,
            "channel": self.channel,
            "value_type": self.value_type,
            "label": self.label,
            "required": self.required,
        }
        if self.description:
            payload["description"] = self.description
        return payload


@dataclass(frozen=True)
class PropDefinition:
    name: str
    kind: str
    label: str
    default: object | None = None
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    unit: str = ""
    hint: str = ""

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {"name": self.name, "kind": self.kind, "label": self.label}
        if self.default is not None:
            payload["default"] = self.default
        if self.options:
            payload["options"] = list(self.options)
        if self.minimum is not None:
            payload["min"] = self.minimum
        if self.maximum is not None:
            payload["max"] = self.maximum
        if self.step is not None:
            payload["step"] = self.step
        if self.unit:
            payload["unit"] = self.unit
        if self.hint:
            payload["hint"] = self.hint
        return payload


@dataclass(frozen=True)
class BindingContract:
    run_required: bool
    run_returns: tuple[str, ...]
    init_optional: bool = True
    stop_optional: bool = True
    context_allowed: bool = False
    max_params: int = 16

    def as_dict(self) -> dict[str, object]:
        return {
            "run_required": self.run_required,
            "run_returns": list(self.run_returns),
            "init_optional": self.init_optional,
            "stop_optional": self.stop_optional,
            "context_allowed": self.context_allowed,
            "max_params": self.max_params,
        }


@dataclass(frozen=True)
class ComponentDefinition:
    id: str
    role: str
    label: str
    category: str
    description: str
    inputs: tuple[PortDefinition, ...]
    outputs: tuple[PortDefinition, ...]
    props: tuple[PropDefinition, ...]
    port_policy: str
    extends: str | None = None
    native: str | None = None
    implementation: str | None = None
    implementation_ref: str | None = None
    execution: Mapping[str, object] | None = None
    resource_binding: Mapping[str, object] | None = None
    binding_contract: BindingContract | None = None

    @property
    def execution_kind(self) -> str:
        """归一化执行提供者；编译器不应继续散落判断 role。"""
        if isinstance(self.execution, Mapping) and isinstance(self.execution.get("kind"), str):
            return str(self.execution["kind"])
        if self.role == "algorithm" and self.implementation:
            return "runtime_algorithm"
        if self.role in ("adapter", "preset"):
            return "project_binding"
        if self.native:
            return "runtime_native"
        if self.role in ("structural", "primitive"):
            return "runtime_primitive"
        return "contract_only"

    def port(self, name: str, direction: str) -> PortDefinition | None:
        ports = self.inputs if direction == "input" else self.outputs
        for candidate in ports:
            if candidate.name == name:
                return candidate
        return None

    def prop(self, name: str) -> PropDefinition | None:
        for candidate in self.props:
            if candidate.name == name:
                return candidate
        return None

    def default_props(self) -> dict[str, object]:
        return {
            prop.name: prop.default for prop in self.props if prop.default is not None
        }

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "id": self.id,
            "role": self.role,
            "port_policy": self.port_policy,
            "inputs": [port.as_dict() for port in self.inputs],
            "outputs": [port.as_dict() for port in self.outputs],
            "props": [prop.as_dict() for prop in self.props],
        }
        if self.description:
            payload["description"] = self.description
        if self.extends:
            payload["extends"] = self.extends
        if self.native:
            payload["native"] = self.native
        if self.implementation:
            payload["implementation"] = self.implementation
        if self.implementation_ref:
            payload["implementation_ref"] = self.implementation_ref
        if self.execution:
            payload["execution"] = dict(self.execution)
        if self.resource_binding:
            payload["resource_binding"] = dict(self.resource_binding)
        if self.binding_contract:
            payload["binding_contract"] = self.binding_contract.as_dict()
        return payload


@dataclass(frozen=True)
class ResolvedRegistry:
    version: int
    hash: str
    components: tuple[ComponentDefinition, ...]
    _index: Mapping[str, ComponentDefinition] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_index", {item.id: item for item in self.components})

    def get(self, component_id: str) -> ComponentDefinition | None:
        return self._index.get(component_id)

    def ids(self) -> tuple[str, ...]:
        return tuple(item.id for item in self.components)


def _diagnostic(code: str, message: str, hint: str, path: str, subject: str, reason: str) -> Diagnostic:
    return Diagnostic(
        code=code,
        level="error",
        phase="resolve",
        message=message,
        hint=hint,
        location=DiagnosticLocation(file=path),
        subject=subject,
        reason=reason,
    )


def _ports(payload: object, key: str) -> tuple[PortDefinition, ...]:
    ports: list[PortDefinition] = []
    if not isinstance(payload, list):
        return ()
    for entry in payload:
        ports.append(
            PortDefinition(
                name=entry["name"],
                channel=entry["channel"],
                value_type=entry["value_type"],
                label=entry.get("label", ""),
                description=entry.get("description") if isinstance(entry.get("description"), str) else "",
                required=bool(entry.get("required", entry["channel"] == "data")),
            )
        )
    return tuple(ports)


def _props(payload: object) -> tuple[PropDefinition, ...]:
    props: list[PropDefinition] = []
    if not isinstance(payload, list):
        return ()
    for entry in payload:
        props.append(
            PropDefinition(
                name=entry["name"],
                kind=entry["kind"],
                label=entry["label"],
                default=entry.get("default"),
                options=tuple(entry.get("options", ())),
                minimum=entry.get("min"),
                maximum=entry.get("max"),
                step=entry.get("step"),
                unit=entry.get("unit") if isinstance(entry.get("unit"), str) else "",
                hint=entry.get("hint") if isinstance(entry.get("hint"), str) else "",
            )
        )
    return tuple(props)


def _binding_contract(payload: object) -> BindingContract | None:
    if not isinstance(payload, Mapping):
        return None
    return BindingContract(
        run_required=bool(payload["run_required"]),
        run_returns=tuple(payload.get("run_returns", ("void",))),
        init_optional=bool(payload.get("init_optional", True)),
        stop_optional=bool(payload.get("stop_optional", True)),
        context_allowed=bool(payload.get("context_allowed", False)),
        max_params=int(payload.get("max_params", 16)),
    )


def _read_descriptors(
    root: Path, source_prefix: str = REGISTRY_FILE
) -> tuple[list[tuple[str, dict]], list[Diagnostic]]:
    diagnostics: list[Diagnostic] = []
    payloads: list[tuple[str, dict]] = []
    for path in sorted(root.rglob("*.json")):
        relative = path.relative_to(root).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            diagnostics.append(
                _diagnostic(EFW0200, f"组件描述符不是合法 JSON：{error.msg}", "修正语法后重新加载注册表", f"{source_prefix}/{relative}", f"descriptor:{relative}", "invalid-json")
            )
            continue
        errors = list(validator_for("component").iter_errors(data))
        for error in errors:
            diagnostics.append(
                _diagnostic(
                    EFW0200,
                    f"组件描述符结构非法：{error.message}",
                    "按 component.schema.json 修正描述符",
                    f"{source_prefix}/{relative}",
                    f"descriptor:{relative}",
                    "descriptor-invalid",
                )
            )
        if not errors and isinstance(data, dict) and isinstance(data.get("id"), str):
            payloads.append((relative, data))
    return payloads, diagnostics


def _merge(
    identifier: str,
    raw: Mapping[str, Mapping],
    cache: dict[str, ComponentDefinition],
    stack: tuple[str, ...],
    diagnostics: list[Diagnostic],
) -> ComponentDefinition | None:
    if identifier in cache:
        return cache[identifier]
    descriptor = raw.get(identifier)
    if descriptor is None:
        return None
    base_id = descriptor.get("extends")
    base: ComponentDefinition | None = None
    if isinstance(base_id, str):
        if base_id in stack:
            diagnostics.append(
                _diagnostic(EFW0200, f"组件继承成环：{' -> '.join((*stack, base_id))}", "拆开 extends 环", f"{REGISTRY_FILE}/{identifier}", f"component:{identifier}", "extends-cycle")
            )
            return None
        base = _merge(base_id, raw, cache, (*stack, identifier), diagnostics)
        if base is None:
            diagnostics.append(
                _diagnostic(EFW0200, f"未知组件基类：{base_id}", "先注册基类，或修正 extends", f"{REGISTRY_FILE}/{identifier}", f"component:{identifier}", "unknown-base")
            )
            return None

    inputs = _ports(descriptor.get("inputs"), "inputs")
    outputs = _ports(descriptor.get("outputs"), "outputs")
    if base is not None:
        inputs = _inherit_ports(base.inputs, inputs, base.id, diagnostics)
        outputs = _inherit_ports(base.outputs, outputs, base.id, diagnostics)
    definition = ComponentDefinition(
        id=identifier,
        role=descriptor["role"],
        label=descriptor["label"],
        category=descriptor.get("category", base.category if base else ""),
        description=descriptor.get("description") or (base.description if base else ""),
        inputs=inputs,
        outputs=outputs,
        props=_props(descriptor.get("props")) or (base.props if base else ()),
        port_policy=descriptor.get("port_policy") or (base.port_policy if base else "fixed"),
        extends=base_id if isinstance(base_id, str) else None,
        native=descriptor.get("native"),
        implementation=descriptor.get("implementation") or descriptor.get("implementation_ref") or (base.implementation if base else None),
        implementation_ref=descriptor.get("implementation_ref") or (base.implementation_ref if base else None),
        execution=descriptor.get("execution") if isinstance(descriptor.get("execution"), Mapping) else (base.execution if base else None),
        resource_binding=descriptor.get("resource_binding") if isinstance(descriptor.get("resource_binding"), Mapping) else (base.resource_binding if base else None),
        binding_contract=_binding_contract(descriptor.get("binding_contract"))
        or (base.binding_contract if base else None),
    )
    cache[identifier] = definition
    return definition


def _inherit_ports(
    base_ports: tuple[PortDefinition, ...],
    child_ports: tuple[PortDefinition, ...],
    base_id: str,
    diagnostics: list[Diagnostic],
) -> tuple[PortDefinition, ...]:
    if not child_ports:
        return base_ports
    merged: list[PortDefinition] = []
    for port in base_ports:
        match = next((candidate for candidate in child_ports if candidate.name == port.name), None)
        if match is None:
            if port.channel == "event":
                diagnostics.append(
                    _diagnostic(EFW0200, f"预设不能删除控制端口 {port.name}", "保留基类控制端口；只能收敛 data 端口", f"{REGISTRY_FILE}/{base_id}", f"component:{base_id}", "preset-port-removed")
                )
            continue
        if match.channel != port.channel or match.value_type != port.value_type:
            diagnostics.append(
                _diagnostic(EFW0200, f"预设不能改写端口 {port.name} 的方向或类型", "端口名、方向、类型必须与基类一致", f"{REGISTRY_FILE}/{base_id}", f"component:{base_id}", "preset-port-override")
            )
            continue
        merged.append(match)
    base_names = {port.name for port in base_ports}
    for port in child_ports:
        if port.name not in base_names:
            diagnostics.append(
                _diagnostic(EFW0200, f"预设不能新增端口 {port.name}", "只在基类端口集合内收窄", f"{REGISTRY_FILE}/{base_id}", f"component:{base_id}", "preset-port-added")
            )
    return tuple(merged)


def _project_descriptor_errors(
    relative: str,
    descriptor: Mapping[str, object],
    base_ids: set[str],
    base_roles: Mapping[str, str],
    base_implementations: set[str],
) -> list[Diagnostic]:
    identifier = str(descriptor.get("id"))
    role = descriptor.get("role")
    source = f"{PROJECT_REGISTRY_FILE}/{relative}"
    problems: list[Diagnostic] = []

    def add(message: str, hint: str, reason: str) -> None:
        problems.append(_diagnostic(EFW0200, message, hint, source, f"component:{identifier}", reason))

    if identifier in base_ids:
        add(f"工程组件不能覆盖内置组件 {identifier}", "使用新 ID；内置契约只能由核心注册表维护", "project-override-builtin")
    if role not in ("adapter", "preset", "algorithm"):
        add(f"工程组件 {identifier} 的角色必须是 adapter、preset 或 algorithm", "底层算法组件必须引用受信任的 EFW 实现", "project-role-unsupported")
    if "native" in descriptor or "implementation" in descriptor:
        add(f"工程组件 {identifier} 不能直接声明 native/implementation", "使用 implementation_ref 引用已注册的 EFW 实现", "project-native-unsupported")
    if "implementation_ref" in descriptor and role != "algorithm":
        add(f"工程组件 {identifier} 只能由 algorithm 角色使用 implementation_ref", "将运行时实现组件声明为 algorithm", "project-implementation-ref-role")
    if role == "algorithm":
        implementation_ref = descriptor.get("implementation_ref")
        if not isinstance(implementation_ref, str) or not implementation_ref:
            add(f"工程算法组件 {identifier} 必须声明 implementation_ref", "选择已注册的 EFW 算法实现", "project-implementation-ref-missing")
        elif implementation_ref not in base_implementations:
            add(f"工程组件 {identifier} 引用了未知实现 {implementation_ref}", "只能引用内置注册表中已接入的 implementation", "project-implementation-ref-unknown")
    execution = descriptor.get("execution")
    if execution is not None:
        if role != "adapter":
            add(f"工程组件 {identifier} 的 execution 只能用于 adapter", "使用 adapter 声明 project_c 组件契约", "project-execution-role")
        if not isinstance(execution, Mapping) or execution.get("kind") != "project_c":
            add(f"工程组件 {identifier} 的 execution.kind 不受支持", "当前只支持 project_c / efw.binding.v1", "project-execution-kind")
        else:
            sources = execution.get("sources")
            if not isinstance(sources, list) or not sources:
                add(f"工程组件 {identifier} 必须声明至少一个 C 源文件", "在 execution.sources 中填写 src/ 或 board/ 下的 .c 文件", "project-execution-sources")
            for key, suffix in (("sources", ".c"), ("headers", ".h")):
                values = execution.get(key, [])
                if not isinstance(values, list):
                    continue
                for value in values:
                    if (
                        not isinstance(value, str)
                        or "\\" in value
                        or value.startswith("/")
                        or ".." in value.split("/")
                        or not (value.startswith("src/") or value.startswith("board/"))
                        or not value.endswith(suffix)
                    ):
                        add(f"工程组件 {identifier} 的 execution.{key} 路径非法：{value!r}", "只能使用项目 src/ 或 board/ 下的 .c/.h 相对路径", "project-execution-path")

            def validate_entrypoints() -> None:
                entrypoints = execution.get("entrypoints")
                if not isinstance(entrypoints, Mapping):
                    return
                input_ports = {
                    item.get("name"): item
                    for item in descriptor.get("inputs", ())
                    if isinstance(item, Mapping) and isinstance(item.get("name"), str)
                }
                output_ports = {
                    item.get("name"): item
                    for item in descriptor.get("outputs", ())
                    if isinstance(item, Mapping) and isinstance(item.get("name"), str)
                }
                prop_names = {
                    item.get("name")
                    for item in descriptor.get("props", ())
                    if isinstance(item, Mapping) and isinstance(item.get("name"), str)
                }
                contract = descriptor.get("binding_contract")
                contract = contract if isinstance(contract, Mapping) else {}
                run_returns = set(contract.get("run_returns", ()))
                max_params = contract.get("max_params", 16)
                max_params = max_params if isinstance(max_params, int) and not isinstance(max_params, bool) else 16
                for phase in ("init", "run", "stop"):
                    raw = entrypoints.get(phase)
                    if raw is None:
                        if phase == "run":
                            add(f"工程组件 {identifier} 缺少 run 入口", "为 project_c 声明 execution.entrypoints.run", "project-entrypoint-run-missing")
                        continue
                    if phase == "init" and contract.get("init_optional", True) is False:
                        add(f"工程组件 {identifier} 不允许 init 入口", "按 binding_contract 删除 init 或允许该生命周期阶段", "project-entrypoint-init-not-allowed")
                    if phase == "stop" and contract.get("stop_optional", True) is False:
                        add(f"工程组件 {identifier} 不允许 stop 入口", "按 binding_contract 删除 stop 或允许该生命周期阶段", "project-entrypoint-stop-not-allowed")
                    if isinstance(raw, str):
                        function = raw
                        args = ()
                        returns = {"kind": "void"}
                    elif isinstance(raw, Mapping):
                        function = raw.get("function")
                        args = raw.get("args", ())
                        returns = raw.get("returns")
                    else:
                        continue
                    if not isinstance(args, list) or not isinstance(returns, Mapping):
                        continue
                    if len(args) > max_params:
                        add(f"工程组件 {identifier} 的 {phase} 入口参数超过 max_params", "减少参数映射或提高 binding_contract.max_params", "project-entrypoint-arity")
                    seen_params: set[int] = set()
                    seen_context = False
                    for index, argument in enumerate(args):
                        if not isinstance(argument, Mapping):
                            continue
                        param = argument.get("param")
                        if not isinstance(param, int) or isinstance(param, bool) or param != index or param in seen_params or param >= max_params:
                            add(f"工程组件 {identifier} 的 {phase} 参数索引非法：{param!r}", "参数索引必须从 0 开始连续且不超过 max_params", "project-entrypoint-param")
                        if isinstance(param, int) and not isinstance(param, bool):
                            seen_params.add(param)
                        source_value = argument.get("source")
                        if not isinstance(source_value, Mapping):
                            continue
                        kind = source_value.get("kind")
                        if kind == "context":
                            if not contract.get("context_allowed", False):
                                add(f"工程组件 {identifier} 的 {phase} 入口不允许 context", "在 binding_contract.context_allowed 中开启 context", "project-entrypoint-context")
                            if seen_context:
                                add(f"工程组件 {identifier} 的 {phase} 入口重复映射 context", "一个入口最多映射一次 context", "project-entrypoint-context-duplicate")
                            seen_context = True
                        elif kind == "prop":
                            if source_value.get("name") not in prop_names:
                                add(f"工程组件 {identifier} 的 {phase} 入口引用了未知属性", "使用 descriptor.props 中声明的属性", "project-entrypoint-prop")
                        elif kind == "port":
                            port = input_ports.get(source_value.get("name"))
                            if phase != "run" or not isinstance(port, Mapping) or port.get("channel") != "data":
                                add(f"工程组件 {identifier} 的 {phase} 入口引用了非法输入端口", "只有 run 可以使用 data 输入端口", "project-entrypoint-input")
                        elif kind == "output":
                            port = output_ports.get(source_value.get("port"))
                            if phase != "run" or not isinstance(port, Mapping) or port.get("channel") != "data":
                                add(f"工程组件 {identifier} 的 {phase} 入口引用了非法输出端口", "只有 run 可以使用 data 输出端口", "project-entrypoint-output")
                    return_kind = returns.get("kind")
                    allowed = run_returns if phase == "run" else {"void", "status"}
                    if return_kind not in allowed:
                        add(f"工程组件 {identifier} 的 {phase} 返回方式不被契约允许", "按 binding_contract 和生命周期选择返回方式", "project-entrypoint-return")
                    if phase != "run" and return_kind == "value":
                        add(f"工程组件 {identifier} 的 {phase} 不能返回 value", "init/stop 只能返回 void 或 status", "project-entrypoint-lifecycle-return")
                    if return_kind == "value":
                        port = output_ports.get(returns.get("port"))
                        if not isinstance(port, Mapping) or port.get("channel") != "data":
                            add(f"工程组件 {identifier} 的 {phase} 返回端口非法", "value 返回必须指向 descriptor.outputs 的 data 端口", "project-entrypoint-return-port")

            validate_entrypoints()

    if role == "preset":
        extends = descriptor.get("extends")
        if not isinstance(extends, str) or not extends:
            add(f"工程 preset {identifier} 必须声明 extends", "基于已允许的 adapter/preset 收窄契约", "project-preset-base-missing")
        elif extends in base_roles and base_roles[extends] not in ("adapter", "preset"):
            add(f"工程 preset {identifier} 不能继承 {extends}", "只能继承 adapter 或 preset", "project-preset-base-role")
        if descriptor.get("binding_contract") is not None:
            add(f"工程 preset {identifier} 不能重写 binding_contract", "绑定阶段契约由基类提供", "project-binding-contract")
        if descriptor.get("port_policy") not in (None, "fixed"):
            add(f"工程 preset {identifier} 的 port_policy 必须是 fixed", "preset 端口固定", "project-port-policy")
    return problems


def load_registry(
    root: Path | None = None,
    project_root: Path | None = None,
    project_descriptors: Mapping[str, Mapping[str, object]] | None = None,
) -> tuple[ResolvedRegistry, tuple[Diagnostic, ...]]:
    base = root or REGISTRY_ROOT
    payloads, diagnostics = _read_descriptors(base)
    raw: dict[str, Mapping] = {}
    for relative, descriptor in payloads:
        identifier = descriptor["id"]
        if identifier in raw:
            diagnostics.append(
                _diagnostic(EFW0103, f"组件 ID 重复：{identifier}", "内置与原生描述符不能重名", f"{REGISTRY_FILE}/{relative}", f"component:{identifier}", "duplicate-id")
            )
            continue
        raw[identifier] = descriptor

    # 第一遍只用于得到内置 ID/角色，避免最终合并时重复报告同一条继承诊断。
    base_cache: dict[str, ComponentDefinition] = {}
    for identifier in sorted(raw):
        _merge(identifier, raw, base_cache, (), [])
    base_ids = set(raw)
    base_roles = {identifier: item.role for identifier, item in base_cache.items()}
    base_implementations = {
        item.implementation for item in base_cache.values() if isinstance(item.implementation, str)
    }

    project_raw: dict[str, Mapping] = {}
    if project_root is not None:
        directory = project_root / PROJECT_REGISTRY_DIR
        if directory.is_dir() or project_descriptors:
            project_payloads: list[tuple[str, dict]] = []
            project_diagnostics: list[Diagnostic] = []
            if directory.is_dir():
                project_payloads, project_diagnostics = _read_descriptors(directory, PROJECT_REGISTRY_FILE)
            diagnostics.extend(project_diagnostics)
            if project_descriptors:
                overridden = {
                    identifier
                    for identifier, descriptor in project_descriptors.items()
                    if isinstance(identifier, str) and isinstance(descriptor, Mapping)
                }
                project_payloads = [
                    (relative, descriptor)
                    for relative, descriptor in project_payloads
                    if descriptor.get("id") not in overridden
                ]
                project_payloads.extend(
                    (f"{identifier}.json", dict(descriptor))
                    for identifier, descriptor in project_descriptors.items()
                    if isinstance(identifier, str) and isinstance(descriptor, Mapping)
                )
            for relative, descriptor in project_payloads:
                identifier = descriptor["id"]
                if identifier in base_ids:
                    diagnostics.append(
                        _diagnostic(EFW0200, f"工程组件不能覆盖内置组件 {identifier}", "使用新 ID；内置契约只能由核心注册表维护", f"{PROJECT_REGISTRY_FILE}/{relative}", f"component:{identifier}", "project-override-builtin")
                    )
                    continue
                if identifier in project_raw:
                    diagnostics.append(
                        _diagnostic(EFW0103, f"工程组件 ID 重复：{identifier}", "每个工程组件使用唯一 ID", f"{PROJECT_REGISTRY_FILE}/{relative}", f"component:{identifier}", "duplicate-id")
                    )
                    continue
                problems = _project_descriptor_errors(
                    relative, descriptor, base_ids, base_roles, base_implementations
                )
                if problems:
                    diagnostics.extend(problems)
                    continue
                project_raw[identifier] = descriptor

    merged_raw = {**raw, **project_raw}
    cache: dict[str, ComponentDefinition] = {}
    for identifier in sorted(merged_raw):
        _merge(identifier, merged_raw, cache, (), diagnostics)
    components = tuple(cache[key] for key in sorted(cache))
    resolved = ResolvedRegistry(
        version=REGISTRY_VERSION,
        hash=digest([item.as_dict() for item in components]),
        components=components,
    )
    return resolved, tuple(sort_diagnostics(diagnostics))


def registry_from_definitions(
    components: Iterable[ComponentDefinition], version: int | None = None
) -> ResolvedRegistry:
    ordered = tuple(sorted(components, key=lambda item: item.id))
    return ResolvedRegistry(
        version=version or REGISTRY_VERSION,
        hash=digest([item.as_dict() for item in ordered]),
        components=ordered,
    )
