"""执行 Provider 能力表。

Provider 是编译器内部的执行能力边界：组件 role 描述契约类别，
execution_kind 决定解析、调度和生成应使用哪种执行语义。

本模块只声明能力和计划操作，不读取工程文件、不生成代码，避免把
project_c/project_binding 的共同 binding 语义继续散落在各编译阶段。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from efw_studio.compiler.algorithms import (
    IMPLEMENTATIONS,
    SUPPORTED_IMPLEMENTATIONS,
    AlgorithmImplementation,
)


@dataclass(frozen=True)
class ExecutionProvider:
    """一个可由解析器和调度器消费的执行能力描述。"""

    name: str
    execution_kinds: frozenset[str]
    operation: str
    binding: bool = False
    allow_init: bool = True
    source_scoped_kinds: frozenset[str] = frozenset()
    component_types: frozenset[str] = frozenset()

    def requires_declared_sources(self, node: Mapping[str, object]) -> bool:
        return node.get("execution_kind") in self.source_scoped_kinds

    def matches(self, node: Mapping[str, object]) -> bool:
        if node.get("execution_kind") not in self.execution_kinds:
            return False
        if self.component_types and node.get("type") not in self.component_types:
            return False
        if self.operation == "algorithm":
            implementation = node.get("implementation")
            return isinstance(implementation, str) and implementation in SUPPORTED_IMPLEMENTATIONS
        return True

    def plan_op(self, node: Mapping[str, object]) -> dict[str, object]:
        if self.operation == "algorithm":
            implementation = node.get("implementation")
            return {"kind": "algorithm", "implementation": implementation or ""}
        if self.operation == "call":
            return {"kind": "call", "binding_phase": "run"}
        if self.operation == "branch":
            node_id = str(node.get("id", ""))
            return {
                "kind": "branch",
                "condition_port": "condition",
                "on_true": {"node": node_id, "port": "true"},
                "on_false": {"node": node_id, "port": "false"},
            }
        if self.operation == "publish":
            props = node.get("props")
            topic_id = props.get("topic_ref", "") if isinstance(props, Mapping) else ""
            return {"kind": "publish", "topic_id": topic_id}
        if self.operation == "poll":
            props = node.get("props")
            topic_id = props.get("topic_ref", "") if isinstance(props, Mapping) else ""
            return {
                "kind": "poll",
                "topic_id": topic_id,
                "inbox_id": f"inbox/{node.get('id', '')}",
            }
        raise ValueError(f"provider {self.name} has no plan operation")


BINDING_PROVIDER = ExecutionProvider(
    name="binding",
    execution_kinds=frozenset({"project_binding", "project_c"}),
    operation="call",
    binding=True,
    source_scoped_kinds=frozenset({"project_c"}),
)

ALGORITHM_PROVIDER = ExecutionProvider(
    name="runtime_algorithm",
    execution_kinds=frozenset({"runtime_algorithm"}),
    operation="algorithm",
    binding=False,
    allow_init=False,
)

BRANCH_PROVIDER = ExecutionProvider(
    name="logic_if",
    execution_kinds=frozenset({"runtime_primitive"}),
    operation="branch",
    binding=False,
    component_types=frozenset({"logic.if"}),
)

PUBLISH_PROVIDER = ExecutionProvider(
    name="event_publisher",
    execution_kinds=frozenset({"runtime_primitive"}),
    operation="publish",
    binding=False,
    component_types=frozenset({"event.publisher"}),
)

POLL_PROVIDER = ExecutionProvider(
    name="event_subscriber",
    execution_kinds=frozenset({"runtime_primitive"}),
    operation="poll",
    binding=False,
    component_types=frozenset({"event.subscriber"}),
)

PROVIDERS: tuple[ExecutionProvider, ...] = (
    BINDING_PROVIDER,
    ALGORITHM_PROVIDER,
    BRANCH_PROVIDER,
    PUBLISH_PROVIDER,
    POLL_PROVIDER,
)


def provider_for_node(node: Mapping[str, object]) -> ExecutionProvider | None:
    """返回节点可用的已实现 Provider；未知实现不会隐式降级。"""
    return next((provider for provider in PROVIDERS if provider.matches(node)), None)


def algorithm_implementation(node: Mapping[str, object]) -> AlgorithmImplementation | None:
    """返回已通过 Algorithm Provider 选择的受信任实现契约。"""
    if provider_for_node(node) is not ALGORITHM_PROVIDER:
        return None
    implementation = node.get("implementation")
    return IMPLEMENTATIONS.get(implementation) if isinstance(implementation, str) else None


def binding_provider_for_kind(execution_kind: object) -> ExecutionProvider | None:
    """按已合并 ComponentDefinition 的 execution_kind 查询 binding Provider。"""
    if execution_kind not in BINDING_PROVIDER.execution_kinds:
        return None
    return BINDING_PROVIDER


def provider_kinds() -> frozenset[str]:
    """返回已实现 Provider 覆盖的 execution_kind 集合。"""
    return frozenset(kind for provider in PROVIDERS for kind in provider.execution_kinds)
