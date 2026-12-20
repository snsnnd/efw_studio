"""内置算法节点的 EFW 实现契约。

组件描述符（component_registry/algorithms）声明画布端口与参数；这里声明这些端口
如何映射到 EFW 核心的固定算法 ABI。两边由测试校验，避免出现第三份能力清单。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AlgorithmImplementation:
    identifier: str
    renderer: str
    header: str
    inputs: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]
    required_inputs: frozenset[str]

    def input_types(self) -> dict[str, str]:
        return dict(self.inputs)

    def output_types(self) -> dict[str, str]:
        return dict(self.outputs)


PID = AlgorithmImplementation(
    identifier="efw.pid",
    renderer="pid",
    header="efw/algorithm/control/pid.h",
    inputs=(
        ("setpoint", "f32"),
        ("feedback", "f32"),
        ("feedforward", "f32"),
    ),
    outputs=(("output", "f32"),),
    required_inputs=frozenset({"setpoint", "feedback"}),
)

MOVING_AVERAGE = AlgorithmImplementation(
    identifier="efw.moving_average",
    renderer="moving_average",
    header="efw/algorithm/filter/moving_average.h",
    inputs=(("in", "f32"),),
    outputs=(("out", "f32"),),
    required_inputs=frozenset({"in"}),
)

IMPLEMENTATIONS: dict[str, AlgorithmImplementation] = {
    PID.identifier: PID,
    MOVING_AVERAGE.identifier: MOVING_AVERAGE,
}

SUPPORTED_IMPLEMENTATIONS = frozenset(IMPLEMENTATIONS)
