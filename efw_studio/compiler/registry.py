"""组件注册表：加载、传递 extends、合并与摘要（§9、§10）。

约束：
- 注册表只描述契约，不含项目函数名、不注入可执行代码。
- 首版注册 13 个通用/结构/原语类型、1 个 native 与 9 个 v1 等价 preset；
  其余未知类型由 resolve 明确报 EFW0200，不静默降级。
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


@dataclass(frozen=True)
class PortDefinition:
    name: str
    channel: str
    value_type: str
    label: str = ""
    required: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "channel": self.channel,
            "value_type": self.value_type,
            "label": self.label,
            "required": self.required,
        }


@dataclass(frozen=True)
class PropDefinition:
    name: str
    kind: str
    label: str
    default: object | None = None
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None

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
    inputs: tuple[PortDefinition, ...]
    outputs: tuple[PortDefinition, ...]
    props: tuple[PropDefinition, ...]
    port_policy: str
    extends: str | None = None
    native: str | None = None
    implementation: str | None = None
    binding_contract: BindingContract | None = None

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
        if self.extends:
            payload["extends"] = self.extends
        if self.native:
            payload["native"] = self.native
        if self.implementation:
            payload["implementation"] = self.implementation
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


def _read_descriptors(root: Path) -> tuple[list[tuple[str, dict]], list[Diagnostic]]:
    diagnostics: list[Diagnostic] = []
    payloads: list[tuple[str, dict]] = []
    for path in sorted(root.rglob("*.json")):
        relative = path.relative_to(root).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            diagnostics.append(
                _diagnostic(EFW0200, f"组件描述符不是合法 JSON：{error.msg}", "修正语法后重新加载注册表", f"{REGISTRY_FILE}/{relative}", f"descriptor:{relative}", "invalid-json")
            )
            continue
        errors = list(validator_for("component").iter_errors(data))
        for error in errors:
            diagnostics.append(
                _diagnostic(
                    EFW0200,
                    f"组件描述符结构非法：{error.message}",
                    "按 component.schema.json 修正描述符",
                    f"{REGISTRY_FILE}/{relative}",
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
        inputs=inputs,
        outputs=outputs,
        props=_props(descriptor.get("props")) or (base.props if base else ()),
        port_policy=descriptor.get("port_policy") or (base.port_policy if base else "fixed"),
        extends=base_id if isinstance(base_id, str) else None,
        native=descriptor.get("native"),
        implementation=descriptor.get("implementation") or (base.implementation if base else None),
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


def load_registry(root: Path | None = None) -> tuple[ResolvedRegistry, tuple[Diagnostic, ...]]:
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

    cache: dict[str, ComponentDefinition] = {}
    for identifier in sorted(raw):
        _merge(identifier, raw, cache, (), diagnostics)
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
