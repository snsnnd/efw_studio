"""Service/Electron 协议的单一来源。

`protocol.json` 由 `tools/gen_protocol.py` 从本文件生成；Service 调度表、
Electron 白名单和门禁都引用同一份方法清单与参数类型。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

API_VERSION = 2

# 值为 JSON 基本类型名；`object|array` 表示迁移 defines 允许两种形状。
ParamType = str


@dataclass(frozen=True)
class MethodSpec:
    name: str
    params: Mapping[str, ParamType]
    required: frozenset[str]

    def as_dict(self) -> dict[str, object]:
        return {
            "params": dict(self.params),
            "required": [name for name in self.params if name in self.required],
        }


def _spec(name: str, params: Mapping[str, ParamType], *required: str) -> MethodSpec:
    missing = set(required) - set(params)
    if missing:
        raise ValueError(f"{name} 的必填参数未声明：{sorted(missing)}")
    return MethodSpec(name=name, params=params, required=frozenset(required))


PROJECT_SPECS = (
    _spec("project.create", {"path": "string", "name": "string"}, "path", "name"),
    _spec("project.import", {"path": "string"}, "path"),
    _spec("project.open", {"path": "string"}, "path"),
    _spec("project.ensure_dir", {"path": "string", "name": "string"}, "path", "name"),
    _spec("project.search", {"path": "string", "query": "string", "regex": "boolean", "case_sensitive": "boolean"}, "path", "query"),
    _spec("file.read", {"path": "string", "name": "string"}, "path", "name"),
    _spec("file.write", {"path": "string", "name": "string", "content": "string", "rev": "string"}, "path", "name", "content", "rev"),
    _spec("component.list", {"path": "string"}, "path"),
    _spec("component.check", {"path": "string", "descriptor": "object"}, "path", "descriptor"),
    _spec("component.save", {"path": "string", "descriptor": "object", "revision": "string"}, "path", "descriptor"),
    _spec("component.delete", {"path": "string", "id": "string", "revision": "string"}, "path", "id"),
    _spec("build.run", {"path": "string"}, "path"),
)

V2_SPECS = (
    _spec("service.capabilities", {}),
    _spec("build.doctor", {"path": "string"}, "path"),
    _spec("blueprint.check", {"path": "string"}, "path"),
    _spec("blueprint.resolve", {"path": "string", "model": "object"}, "path", "model"),
    _spec("blueprint.save", {"path": "string", "operation_id": "string", "model": "object", "revisions": "object", "layout": "object"}, "path", "operation_id", "model", "revisions"),
    _spec("blueprint.apply", {"path": "string", "operation_id": "string", "operations": "array", "revisions": "object"}, "path", "operation_id", "operations", "revisions"),
    _spec("blueprint.connection.check", {"path": "string", "from_node": "string", "from_port": "string", "to_node": "string", "to_port": "string", "channel": "string", "model": "object", "id": "string"}, "path", "from_node", "from_port", "to_node", "to_port"),
    _spec("generate.v2.preview", {"path": "string"}, "path"),
    _spec("generate.v2.commit", {"path": "string", "token": "string", "operation_id": "string"}, "path", "token", "operation_id"),
)

TARGET_SPECS = (
    _spec("target.profiles", {}),
    _spec("target.capabilities", {"path": "string"}, "path"),
    _spec("target.inspect", {"path": "string"}, "path"),
    _spec("target.flash.plan", {"path": "string", "artifact": "string", "allow_unmanifested": "boolean", "reason": "string"}, "path"),
    _spec("target.flash", {"path": "string", "artifact": "string", "allow_destructive": "boolean", "reason": "string", "allow_unmanifested": "boolean"}, "path", "allow_destructive", "reason"),
    _spec("target.debug.plan", {"path": "string", "artifact": "string"}, "path"),
)

SPECS = (*PROJECT_SPECS, *V2_SPECS, *TARGET_SPECS)
SPEC_BY_NAME = {spec.name: spec for spec in SPECS}
PROJECT_METHODS = tuple(spec.name for spec in PROJECT_SPECS)
V2_METHODS = tuple(spec.name for spec in V2_SPECS)
METHODS = tuple(spec.name for spec in SPECS)


def _matches(value: object, kind: ParamType) -> bool:
    if kind == "any":
        return True
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "object":
        return isinstance(value, Mapping)
    if kind == "array":
        return isinstance(value, (list, tuple))
    if kind == "object|array":
        return isinstance(value, (Mapping, list, tuple))
    return False


def validate_params(method: str, params: Mapping[str, object]) -> list[str]:
    """校验 RPC 参数名与 JSON 形状；不解释业务语义。"""
    spec = SPEC_BY_NAME.get(method)
    if spec is None:
        return [f"未知方法：{method}"]
    problems: list[str] = []
    unknown = sorted(set(params) - set(spec.params))
    if unknown:
        problems.append(f"未知参数：{', '.join(unknown)}")
    for name, kind in spec.params.items():
        if name not in params:
            if name in spec.required:
                problems.append(f"缺少参数：{name}")
            continue
        value = params[name]
        # 可选参数显式传 null 等价于省略。
        if value is None and name not in spec.required:
            continue
        if not _matches(value, kind):
            problems.append(f"参数 {name} 应为 {kind}")
    return problems
