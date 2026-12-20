"""blueprint.apply 的稳定操作与事务行为。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.fsutil import ServiceError, revision_of
from efw_studio.studio import v2


class BlueprintApplyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="efw_apply_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "src").mkdir()
        (self.root / "efw.json").write_text(json.dumps({
            "version": 2,
            "name": "apply_demo",
            "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "components": [],
            "links": [],
        }), encoding="utf-8")

    def revisions(self) -> dict[str, str]:
        return {
            "model": revision_of((self.root / "efw.json").read_bytes()),
            "layout": "",
        }

    def test_apply_insert_defaults_and_replay(self) -> None:
        operations = [
            {"op": "insert_component", "id": "main", "type": "module"},
            {"op": "insert_component", "id": "tick", "type": "task.tick", "parent": "main"},
            {"op": "set_property", "id": "tick", "key": "period_ms", "value": 20},
        ]
        revisions = self.revisions()
        first = v2.blueprint_apply(str(self.root), "apply-1", operations, revisions)
        self.assertTrue(first["saved"])
        self.assertFalse(first["replayed"])
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        self.assertEqual(model["components"][1]["props"]["period_ms"], 20)
        self.assertEqual(model["components"][0]["source_dir"], "src/main")
        self.assertTrue((self.root / "layout.json").is_file())

        replay = v2.blueprint_apply(str(self.root), "apply-1", operations, revisions)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["revisions"], first["revisions"])

    def test_remove_cascades_components_links_and_layout(self) -> None:
        operations = [
            {"op": "insert_component", "id": "main", "type": "module"},
            {"op": "insert_component", "id": "tick", "type": "task.tick", "parent": "main"},
        ]
        v2.blueprint_apply(str(self.root), "apply-create", operations, self.revisions())
        model_revision = revision_of((self.root / "efw.json").read_bytes())
        layout_revision = revision_of((self.root / "layout.json").read_bytes())
        result = v2.blueprint_apply(
            str(self.root),
            "apply-remove",
            [{"op": "remove_component", "id": "main"}],
            {"model": model_revision, "layout": layout_revision},
        )
        self.assertEqual(result["removed"], ["main", "tick"])
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        layout = json.loads((self.root / "layout.json").read_text(encoding="utf-8"))
        self.assertEqual(model["components"], [])
        self.assertEqual(layout["nodes"], {})

    def test_apply_link_property_label_and_binding_mutations(self) -> None:
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        model["components"] = [
            {"id": "main", "type": "module"},
            {"id": "sensor", "type": "sensor.custom", "parent": "main", "props": {"period_ms": 1}},
            {"id": "actuator", "type": "actuator.custom", "parent": "main"},
        ]
        (self.root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
        revisions = self.revisions()
        result = v2.blueprint_apply(
            str(self.root),
            "apply-mutations",
            [
                {"op": "set_property", "id": "sensor", "key": "period_ms", "value": 10},
                {"op": "set_label", "id": "sensor", "label": "Input"},
                {"op": "set_binding", "id": "sensor", "name": "run", "function": "read_sensor"},
                {"op": "insert_link", "link": {
                    "id": "sensor_actuator", "kind": "connection", "channel": "event",
                    "from": {"node": "sensor", "port": "run"},
                    "to": {"node": "actuator", "port": "run"},
                }},
            ],
            revisions,
        )
        self.assertEqual(len(result["applied"]), 4)
        next_revision = result["revisions"]["efw.json"]
        cleared = v2.blueprint_apply(
            str(self.root),
            "apply-clear-binding",
            [{"op": "set_binding", "id": "sensor", "name": "run", "clear": True}],
            {"model": next_revision},
        )
        self.assertTrue(cleared["saved"])
        saved = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        sensor = next(item for item in saved["components"] if item["id"] == "sensor")
        self.assertEqual(sensor["props"]["period_ms"], 10)
        self.assertEqual(sensor["label"], "Input")
        self.assertNotIn("bindings", sensor)
        self.assertEqual(saved["links"][0]["id"], "sensor_actuator")

    def test_revision_conflict_does_not_write(self) -> None:
        stale_revision = self.revisions()["model"]
        v2.blueprint_apply(
            str(self.root), "apply-before-conflict",
            [{"op": "insert_component", "id": "main", "type": "module"}],
            {"model": stale_revision, "layout": ""},
        )
        before = (self.root / "efw.json").read_bytes()
        with self.assertRaises(ServiceError) as raised:
            v2.blueprint_apply(
                str(self.root), "apply-conflict",
                [{"op": "set_label", "id": "main", "label": "x"}],
                {"model": stale_revision},
            )
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertEqual((self.root / "efw.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
