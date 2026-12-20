"""组件树与 EFW 公开能力的对照门禁。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from efw_studio.compiler.registry import load_registry

REPO = Path(__file__).resolve().parents[2]
CAPABILITIES = REPO / "efw" / "capabilities.json"


class CapabilityAuditTest(unittest.TestCase):
    def setUp(self) -> None:
        self.registry, diagnostics = load_registry()
        self.assertEqual(diagnostics, ())
        self.manifest = json.loads(CAPABILITIES.read_text(encoding="utf-8"))

    def test_every_studio_component_maps_to_an_efw_capability(self) -> None:
        mapped: dict[str, str] = {}
        for capability in self.manifest["capabilities"]:
            self.assertIn(capability["status"], {"exposed", "partial", "studio"})
            if capability["status"] in {"exposed", "partial"}:
                self.assertTrue(capability["components"], capability["id"])
            for component in capability["components"]:
                identifier = component["id"]
                self.assertNotIn(identifier, mapped, f"{identifier} 重复映射")
                mapped[identifier] = component["category"]
        components = {item.id: item.category for item in self.registry.components}
        self.assertEqual(set(mapped), set(components))
        self.assertEqual(mapped, components)

    def test_components_and_ports_have_hover_descriptions(self) -> None:
        for component in self.registry.components:
            self.assertTrue(component.description, component.id)
            for port in (*component.inputs, *component.outputs):
                self.assertTrue(port.description, f"{component.id}.{port.name}")

    def test_capability_sources_exist(self) -> None:
        for capability in self.manifest["capabilities"]:
            for source in capability.get("source", []):
                self.assertTrue((REPO / source).is_file(), f"{capability['id']} 缺少 {source}")

    def test_deferred_capabilities_are_not_silently_exposed(self) -> None:
        deferred = {item["id"] for item in self.manifest["deferred"]}
        planned = [item["planned_component"] for item in self.manifest["deferred"]]
        self.assertTrue(deferred)
        self.assertEqual(len(planned), len(set(planned)))
        self.assertFalse(set(planned) & {item.id for item in self.registry.components})
        self.assertIn("efw.algorithm.low_pass", deferred)
        self.assertIn("efw.hal.pwm", deferred)
        self.assertIn("efw.sensor.line_tracking", deferred)

    def test_deferred_ids_are_unique(self) -> None:
        deferred = [item["id"] for item in self.manifest["deferred"]]
        self.assertEqual(len(deferred), len(set(deferred)))
        capabilities = [item["id"] for item in self.manifest["capabilities"]]
        self.assertEqual(len(capabilities), len(set(capabilities)))
        self.assertFalse(set(capabilities) & set(deferred))


if __name__ == "__main__":
    unittest.main()
