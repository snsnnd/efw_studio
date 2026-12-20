"""算法组件：共享描述符、EFW ABI、执行计划与生成调用的闭合验证。"""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from efw_studio.compiler.algorithms import IMPLEMENTATIONS
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.compiler.registry import load_registry
from efw_studio.project_session import load_snapshot

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "schemas" / "fixtures" / "algorithm_demo_project"


def model() -> dict:
    return json.loads((PROJECT / "efw.json").read_text(encoding="utf-8"))


def artifacts(result) -> dict[str, str]:
    return {item.name: item.content for item in result.artifacts}


class AlgorithmDescriptorTest(unittest.TestCase):
    def test_descriptors_match_efw_algorithm_abi(self) -> None:
        registry, diagnostics = load_registry()
        self.assertEqual(diagnostics, ())
        algorithms = [item for item in registry.components if item.role == "algorithm"]
        self.assertEqual([item.id for item in algorithms], ["control.pid", "filter.moving_average"])
        for component in algorithms:
            self.assertIn(component.implementation, IMPLEMENTATIONS)
            spec = IMPLEMENTATIONS[component.implementation]
            data_inputs = {
                port.name: port.value_type
                for port in component.inputs
                if port.channel == "data"
            }
            required = {
                port.name
                for port in component.inputs
                if port.channel == "data" and port.required
            }
            data_outputs = {
                port.name: port.value_type
                for port in component.outputs
                if port.channel == "data"
            }
            self.assertEqual(data_inputs, spec.input_types())
            self.assertEqual(required, set(spec.required_inputs))
            self.assertEqual(data_outputs, spec.output_types())


class AlgorithmCompileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = load_snapshot(PROJECT)

    def test_plan_uses_algorithm_ops(self) -> None:
        checked = check_project(self.snapshot)
        self.assertTrue(checked.ok, msg="\n".join(item.message for item in checked.diagnostics))
        steps = checked.plan["tasks"][0]["steps"]
        ops = {step["node_id"]: step["op"] for step in steps}
        self.assertEqual(ops["pid"], {"kind": "algorithm", "implementation": "efw.pid"})
        self.assertEqual(
            ops["filter"], {"kind": "algorithm", "implementation": "efw.moving_average"}
        )
        nodes = {node["id"]: node for node in checked.graph.nodes}
        self.assertEqual(nodes["pid"]["implementation"], "efw.pid")
        self.assertEqual(nodes["pid"]["props"]["kp"], 1.5)
        self.assertEqual(nodes["pid"]["props"]["integral_min"], 0.0)

    def test_generation_calls_efw_core_algorithms(self) -> None:
        result = compile_project(self.snapshot)
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = artifacts(result)
        app = content["generated/efw_app.c"]
        self.assertIn('#include "efw/algorithm/control/pid.h"', app)
        self.assertIn('#include "efw/algorithm/filter/moving_average.h"', app)
        self.assertIn("efw_pid_run(&efw_algo_pid", app)
        self.assertIn("efw_moving_avg_run(&efw_algo_filter", app)
        self.assertIn(".dt = 0.01f", app)
        self.assertIn("efw_algo_pid.kp = 1.5f;", app)
        self.assertIn("efw_algo_pid.anti_windup = 1u;", app)
        self.assertIn("efw_algo_filter.capacity = 8u;", app)
        self.assertIn("efw_slot_pid_output_set(out_pid.output);", app)
        self.assertIn("efw_slot_filter_out_set(filtered);", app)
        self.assertIn("efw_pid_reset(&efw_algo_pid);", app)
        self.assertIn("efw_moving_avg_reset(&efw_algo_filter);", app)
        plan = json.loads(content["generated/schedule.json"])
        self.assertEqual(
            [step["op"] for step in plan["tasks"][0]["steps"] if step["op"]["kind"] == "algorithm"],
            [
                {"kind": "algorithm", "implementation": "efw.pid"},
                {"kind": "algorithm", "implementation": "efw.moving_average"},
            ],
        )

    def test_algorithm_is_rejected_in_init_task(self) -> None:
        changed = copy.deepcopy(model())
        tick = next(item for item in changed["components"] if item["id"] == "control_tick")
        tick["type"] = "task.init"
        tick.pop("props", None)
        for link in changed["links"]:
            if link["from"]["node"] == "control_tick":
                link["from"]["port"] = "init"
        with tempfile.TemporaryDirectory(prefix="efw_algorithm_init_") as work:
            tmp = Path(work) / "algorithm_demo"
            shutil.copytree(PROJECT, tmp)
            (tmp / "efw.json").write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
            checked = check_project(load_snapshot(tmp))
        self.assertFalse(checked.ok)
        self.assertIn("algorithm-in-init", {item.reason for item in checked.diagnostics})


if __name__ == "__main__":
    unittest.main()
