"""M1 结构正反例：schema 定义唯一结构，生成类型只做静态提示。

本文件只证明 JSON Schema 2020-12 的接受/拒绝边界；错误码映射（EFW0100/0101/0102）
由 compiler/schema.py 的测试覆盖，不在结构用例里重复。
"""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

REPO = Path(__file__).resolve().parents[2]
SCHEMAS = REPO / "schemas"


def load(name: str) -> dict:
    return json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(load(name))


def fixture() -> dict:
    return json.loads((SCHEMAS / "fixtures" / "sensor_demo.efw.json").read_text(encoding="utf-8"))


def node(model: dict, node_id: str) -> dict:
    for component in model["components"]:
        if component["id"] == node_id:
            return component
    raise AssertionError(f"fixture 缺少节点 {node_id}")


def read_binding() -> dict:
    return {
        "function": "read_sensor",
        "args": [],
        "returns": {"kind": "value", "port": "value"},
    }


class SchemaSelfTest(unittest.TestCase):
    def test_schemas_are_valid_draft_2020_12(self) -> None:
        for name in ("blueprint-v2", "blueprint-ir", "component", "schedule"):
            with self.subTest(schema=name):
                Draft202012Validator.check_schema(load(name))

    def test_generated_types_import(self) -> None:
        from efw_studio.generated import blueprint_ir, blueprint_v2, component, schedule

        self.assertEqual(blueprint_v2.EfwModelV2.__name__, "EfwModelV2")
        self.assertEqual(blueprint_ir.ResolvedGraphView.__name__, "ResolvedGraphView")
        self.assertEqual(component.ComponentDescriptor.__name__, "ComponentDescriptor")
        self.assertEqual(schedule.ExecutionPlanView.__name__, "ExecutionPlanView")


class BlueprintModelTest(unittest.TestCase):
    def assert_valid(self, model: dict) -> None:
        errors = sorted(validator("blueprint-v2").iter_errors(model), key=lambda e: list(e.path))
        self.assertEqual(errors, [], msg="\n".join(e.message for e in errors))

    def assert_invalid(self, model: dict) -> None:
        self.assertNotEqual(list(validator("blueprint-v2").iter_errors(model)), [])

    def test_sensor_demo_fixture_is_valid(self) -> None:
        self.assert_valid(fixture())

    def test_previous_read_and_declared_ports_are_valid(self) -> None:
        model = fixture()
        node(model, "output")["ports"] = {
            "inputs": [
                {"name": "measured", "value_type": "f32"},
                {"name": "target", "value_type": "f32"},
            ],
            "outputs": [],
        }
        model["links"][1]["read"] = "previous"
        model["components"].append(
            {
                "id": "imu",
                "type": "sensor.imu",
                "parent": "sensing",
                "bindings": {
                    "run": {"function": "imu_sample", "args": [], "returns": {"kind": "void"}}
                },
            }
        )
        self.assert_valid(model)

    def test_version_must_be_2(self) -> None:
        model = fixture()
        model["version"] = 1
        self.assert_invalid(model)

    def test_unknown_execution_field_rejected(self) -> None:
        model = fixture()
        node(model, "sensor")["slow_mode"] = True
        self.assert_invalid(model)

    def test_unknown_root_field_rejected(self) -> None:
        model = fixture()
        model["modules"] = []
        self.assert_invalid(model)

    def test_module_cannot_declare_bindings(self) -> None:
        model = fixture()
        node(model, "sensing")["bindings"] = {"run": read_binding()}
        self.assert_invalid(model)

    def test_module_cannot_declare_ports(self) -> None:
        model = fixture()
        node(model, "sensing")["ports"] = {"inputs": [], "outputs": []}
        self.assert_invalid(model)

    def test_binding_requirement_is_semantic_not_schema_shape(self) -> None:
        model = fixture()
        node(model, "sensor")["bindings"] = {}
        self.assert_valid(model)

    def test_component_specific_ports_are_semantic_not_schema_shape(self) -> None:
        model = fixture()
        model["components"].append(
            {
                "id": "imu",
                "type": "sensor.imu",
                "parent": "sensing",
                "ports": {"inputs": [], "outputs": [{"name": "yaw", "value_type": "f32"}]},
                "bindings": {
                    "run": {"function": "imu_sample", "args": [], "returns": {"kind": "void"}}
                },
            }
        )
        self.assert_valid(model)

    def test_source_dir_only_on_module(self) -> None:
        model = fixture()
        node(model, "sensor")["source_dir"] = "src/sensing"
        self.assert_invalid(model)

    def test_tick_ms_must_be_positive(self) -> None:
        model = fixture()
        model["tick_ms"] = 0
        self.assert_invalid(model)

    def test_ids_are_lowercase(self) -> None:
        model = fixture()
        node(model, "sensor")["id"] = "Sensor"
        self.assert_invalid(model)

    def test_transition_link_rejects_read(self) -> None:
        model = fixture()
        model["links"].append(
            {
                "id": "t_enter",
                "kind": "transition",
                "channel": "event",
                "from": {"node": "sensor", "port": "done"},
                "to": {"node": "output", "port": "run"},
                "read": "current",
            }
        )
        self.assert_invalid(model)

    def test_absolute_source_dir_rejected(self) -> None:
        model = fixture()
        node(model, "sensing")["source_dir"] = "../outside"
        self.assert_invalid(model)


class ResolvedGraphTest(unittest.TestCase):
    def test_empty_graph_is_valid(self) -> None:
        graph = {
            "version": 1,
            "nodes": [],
            "bindings": [],
            "contexts": [],
            "records": [],
            "slots": [],
            "topics": [],
            "tasks": [],
        }
        self.assertEqual(list(validator("blueprint-ir").iter_errors(graph)), [])

    def test_slot_must_be_read_only_static(self) -> None:
        base = {
            "id": "slot/sensor/value",
            "owner": {"node": "sensor", "port": "value"},
            "module": "sensing",
            "value_type": "f32",
            "name": "value",
            "initial": None,
            "observable": True,
            "writable": False,
            "storage": "static",
            "consumers": ["l_sensor_output"],
        }
        graph = {
            "version": 1,
            "nodes": [],
            "bindings": [],
            "contexts": [],
            "records": [],
            "slots": [copy.deepcopy(base)],
            "topics": [],
            "tasks": [],
        }
        self.assertEqual(list(validator("blueprint-ir").iter_errors(graph)), [])
        graph["slots"][0]["writable"] = True
        self.assertNotEqual(list(validator("blueprint-ir").iter_errors(graph)), [])

    def test_task_config_is_closed(self) -> None:
        graph = {
            "version": 1,
            "nodes": [],
            "bindings": [],
            "contexts": [],
            "records": [],
            "slots": [],
            "topics": [],
            "tasks": [
                {
                    "id": "task/sensing/sample_tick",
                    "module": "sensing",
                    "config": {"period_ms": 10},
                    "owned_nodes": ["sensor"],
                }
            ],
        }
        self.assertNotEqual(list(validator("blueprint-ir").iter_errors(graph)), [])


class ComponentDescriptorTest(unittest.TestCase):
    def descriptor(self) -> dict:
        return {
            "version": 1,
            "id": "sensor.custom",
            "role": "adapter",
            "label": "标量传感器",
            "category": "输入设备",
            "inputs": [{"name": "run", "channel": "event", "value_type": "void"}],
            "outputs": [
                {"name": "done", "channel": "event", "value_type": "void"},
                {"name": "value", "channel": "data", "value_type": "f32"},
            ],
            "props": [],
            "port_policy": "instance_data",
            "binding_contract": {
                "run_required": True,
                "init_optional": True,
                "stop_optional": True,
                "run_returns": ["void", "value", "status"],
                "context_allowed": True,
            },
        }

    def assertInvalid(self, descriptor: dict) -> None:
        self.assertNotEqual(list(validator("component").iter_errors(descriptor)), [])

    def test_descriptor_is_valid(self) -> None:
        self.assertEqual(list(validator("component").iter_errors(self.descriptor())), [])

    def test_extends_and_native_are_exclusive(self) -> None:
        descriptor = self.descriptor()
        descriptor["extends"] = "sensor.imu"
        descriptor["native"] = "hal.gpio_in"
        self.assertInvalid(descriptor)

    def test_instance_data_ports_belong_to_adapter(self) -> None:
        descriptor = self.descriptor()
        descriptor["role"] = "preset"
        descriptor["extends"] = "sensor.custom"
        self.assertInvalid(descriptor)

    def test_adapter_requires_binding_contract(self) -> None:
        descriptor = self.descriptor()
        del descriptor["binding_contract"]
        self.assertInvalid(descriptor)

    def test_preset_requires_extends(self) -> None:
        descriptor = self.descriptor()
        descriptor["port_policy"] = "fixed"
        descriptor["role"] = "preset"
        del descriptor["binding_contract"]
        self.assertInvalid(descriptor)

        descriptor = {
            "version": 1,
            "id": "hal.gpio_in",
            "role": "native",
            "label": "GPIO 输入",
            "category": "输入设备",
            "native": "stm32.hal.gpio_in",
            "inputs": [],
            "outputs": [{"name": "value", "channel": "data", "value_type": "bool"}],
            "props": [],
            "port_policy": "fixed",
            "resource_binding": {
                "capability": "efw.hal.gpio_input",
                "abi": "efw.hal.v1",
                "activation": "tick",
                "resource_kind": "gpio_input",
            },
        }
        self.assertEqual(list(validator("component").iter_errors(descriptor)), [])

    def test_native_requires_resource_binding(self) -> None:
        descriptor = self.descriptor()
        descriptor.update({"role": "native", "native": "stm32.hal.gpio_in"})
        self.assertInvalid(descriptor)


if __name__ == "__main__":
    unittest.main()
