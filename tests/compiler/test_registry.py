"""注册表：加载、继承合并、摘要与拒绝非法覆盖。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.compiler.registry import (
    REGISTRY_ROOT,
    load_registry,
    registry_from_definitions,
)

FROZEN_IDS = (
    "actuator.custom",
    "actuator.motor",
    "control.line",
    "control.pid",
    "event.publisher",
    "event.subscriber",
    "event.topic",
    "filter.moving_average",
    "hal.gpio_in",
    "input.command",
    "logic.if",
    "module",
    "processor.custom",
    "sensor.custom",
    "sensor.encoder",
    "sensor.imu",
    "state.branch",
    "state.state",
    "system.action",
    "task.init",
    "task.tick",
    "telemetry.command",
    "telemetry.publish",
    "ui.display",
    "ui.service",
)

PRESET_IDS = (
    "control.line",
    "input.command",
    "sensor.encoder",
    "sensor.imu",
    "telemetry.command",
    "telemetry.publish",
    "ui.display",
    "ui.service",
)


class BuiltInRegistryTest(unittest.TestCase):
    def test_registry_contains_only_frozen_types(self) -> None:
        registry, diagnostics = load_registry()
        self.assertEqual(diagnostics, ())
        self.assertEqual(registry.ids(), FROZEN_IDS)

    def test_registry_hash_is_stable_and_order_independent(self) -> None:
        first, _ = load_registry()
        second, _ = load_registry()
        self.assertEqual(first.hash, second.hash)
        shuffled = registry_from_definitions(reversed(first.components))
        self.assertEqual(shuffled.hash, first.hash)
        self.assertEqual(len(shuffled.hash), 64)

    def test_adapter_ports_and_defaults(self) -> None:
        registry, _ = load_registry()
        sensor = registry.get("sensor.custom")
        assert sensor is not None
        self.assertEqual(
            [(port.name, port.channel, port.value_type) for port in sensor.inputs],
            [("run", "event", "void")],
        )
        self.assertEqual(
            [(port.name, port.channel) for port in sensor.outputs],
            [("done", "event"), ("value", "data")],
        )
        self.assertIsNotNone(sensor.binding_contract)
        self.assertEqual(sensor.port_policy, "instance_data")
        tick = registry.get("task.tick")
        assert tick is not None
        self.assertEqual(tick.default_props()["period_ms"], 10)

    def test_descriptors_are_in_repo(self) -> None:
        files = sorted(path.name for path in REGISTRY_ROOT.rglob("*.json"))
        self.assertEqual(len(files), len(FROZEN_IDS))

    def test_presets_inherit_system_action_ports(self) -> None:
        registry, _ = load_registry()
        for identifier in PRESET_IDS:
            preset = registry.get(identifier)
            assert preset is not None
            self.assertEqual(preset.role, "preset")
            self.assertEqual(preset.extends, "system.action")
            self.assertEqual(identifier, preset.id)
            self.assertEqual(
                [(port.name, port.channel, port.value_type) for port in preset.inputs],
                [("run", "event", "void")],
            )
            self.assertEqual(
                [(port.name, port.channel, port.value_type) for port in preset.outputs],
                [("done", "event", "void")],
            )
            self.assertIsNotNone(preset.binding_contract)
            self.assertFalse(preset.binding_contract.context_allowed)
        self.assertEqual(registry.get("system.action").outputs[0].name, "done")

    def test_motor_exposes_signed_target_and_lifecycle_bindings(self) -> None:
        registry, _ = load_registry()
        motor = registry.get("actuator.motor")
        assert motor is not None
        self.assertEqual(motor.role, "adapter")
        self.assertEqual(
            [(port.name, port.channel, port.value_type, port.required) for port in motor.inputs],
            [
                ("run", "event", "void", False),
                ("target", "data", "f32", False),
            ],
        )
        self.assertEqual(
            [(port.name, port.channel, port.value_type) for port in motor.outputs],
            [("done", "event", "void")],
        )
        self.assertEqual(motor.binding_contract.run_returns, ("void", "status"))
        self.assertTrue(motor.binding_contract.init_optional)
        self.assertTrue(motor.binding_contract.stop_optional)


class InheritanceTest(unittest.TestCase):
    def write(self, root: Path, name: str, payload: dict) -> None:
        (root / f"{name}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def base(self) -> dict:
        return {
            "version": 1,
            "id": "sensor.custom",
            "role": "adapter",
            "label": "自定义传感器",
            "inputs": [{"name": "run", "channel": "event", "value_type": "void"}],
            "outputs": [
                {"name": "done", "channel": "event", "value_type": "void"},
                {"name": "value", "channel": "data", "value_type": "f32"},
            ],
            "props": [{"name": "scale", "kind": "number", "label": "系数", "default": 1.0}],
            "port_policy": "instance_data",
            "binding_contract": {"run_required": True, "run_returns": ["void", "value"]},
        }

    def test_preset_inherits_and_narrows_data_ports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, "base", self.base())
            self.write(
                root,
                "imu",
                {
                    "version": 1,
                    "id": "sensor.imu",
                    "role": "preset",
                    "extends": "sensor.custom",
                    "label": "姿态采样",
                    "inputs": [],
                    "outputs": [
                        {"name": "done", "channel": "event", "value_type": "void"},
                        {"name": "value", "channel": "data", "value_type": "f32"},
                    ],
                    "props": [],
                    "port_policy": "fixed",
                },
            )
            registry, diagnostics = load_registry(root)
        self.assertEqual([item.code for item in diagnostics], [])
        imu = registry.get("sensor.imu")
        assert imu is not None
        self.assertEqual([port.name for port in imu.outputs], ["done", "value"])
        self.assertIsNotNone(imu.binding_contract)

    def test_preset_cannot_add_port(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, "base", self.base())
            self.write(
                root,
                "imu",
                {
                    "version": 1,
                    "id": "sensor.imu",
                    "role": "preset",
                    "extends": "sensor.custom",
                    "label": "姿态采样",
                    "inputs": [],
                    "outputs": [
                        {"name": "done", "channel": "event", "value_type": "void"},
                        {"name": "yaw", "channel": "data", "value_type": "f32"},
                    ],
                    "props": [],
                    "port_policy": "fixed",
                },
            )
            _, diagnostics = load_registry(root)
        self.assertEqual([item.code for item in diagnostics], ["EFW0200"])
        self.assertEqual(diagnostics[0].reason, "preset-port-added")

    def test_unknown_base_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(
                root,
                "imu",
                {
                    "version": 1,
                    "id": "sensor.imu",
                    "role": "preset",
                    "extends": "sensor.missing",
                    "label": "姿态采样",
                    "inputs": [],
                    "outputs": [],
                    "props": [],
                    "port_policy": "fixed",
                },
            )
            _, diagnostics = load_registry(root)
        self.assertEqual(diagnostics[0].code, "EFW0200")
        self.assertEqual(diagnostics[0].reason, "unknown-base")

    def test_invalid_descriptor_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = self.base()
            payload["role"] = "preset"
            self.write(root, "base", payload)
            registry, diagnostics = load_registry(root)
        self.assertTrue(diagnostics)
        self.assertEqual({item.code for item in diagnostics}, {"EFW0200"})
        self.assertEqual(registry.ids(), ())


if __name__ == "__main__":
    unittest.main()
