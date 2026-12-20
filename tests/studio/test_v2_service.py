"""Studio v2 适配层：能力、只读检查与版本门禁。"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.fsutil import ServiceError
from efw_studio.project import open_project
from efw_studio.service import Service
from efw_studio.studio import v2


def write_v1(root: Path) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "efw.json").write_text(
        json.dumps(
            {
                "version": 1,
                "name": "studio_v1",
                "tick_ms": 1,
                "platform": {"kind": "host"},
                "components": [
                    {"id": "m", "type": "module", "source_dir": "src"},
                    {"id": "tick", "type": "task.tick", "parent": "m", "props": {"period_ms": 10}},
                ],
                "links": [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def write_v2(root: Path) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "efw.json").write_text(
        json.dumps(
            {
                "version": 2,
                "name": "studio_v2",
                "tick_ms": 1,
                "platform": {"kind": "host", "profile": "host_default"},
                "components": [
                    {"id": "m", "type": "module", "source_dir": "src"},
                    {"id": "tick", "type": "task.tick", "parent": "m"},
                ],
                "links": [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


class StudioV2ServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_v2_service_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_capabilities_list_v2_methods(self) -> None:
        result = v2.capabilities()
        self.assertEqual(result["api_version"], 2)
        self.assertEqual(result["project_versions"], [2])
        self.assertIn("generate.v2.commit", result["methods"])
        self.assertIn("blueprint.connection.check", result["methods"])
        self.assertNotIn("project.migrate.preview", result["methods"])

    def test_v1_open_is_unsupported(self) -> None:
        write_v1(self.root)
        with self.assertRaises(ServiceError) as raised:
            open_project(str(self.root))
        self.assertEqual(raised.exception.code, "UNSUPPORTED")

    def test_v2_open_returns_layout_and_warnings(self) -> None:
        write_v2(self.root)
        (self.root / "layout.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "nodes": {"tick": {"x": 10, "y": 20}, "ghost": {"x": 0, "y": 0}},
                    "views": {"m": {"tx": 0, "ty": 0, "scale": 1}},
                }
            ),
            encoding="utf-8",
        )
        opened = open_project(str(self.root))
        self.assertEqual(opened["layout"]["nodes"], {"tick": {"x": 10.0, "y": 20.0}})
        self.assertEqual(len(opened["layout_revision"]), 12)
        self.assertIsNone(opened["layout_error"])
        self.assertEqual([item["code"] for item in opened["layout_warnings"]], ["LAYOUT_NODE_UNKNOWN"])
        self.assertTrue(opened["capabilities"]["blueprint_save"])

    def test_v2_open_keeps_corrupt_layout_error(self) -> None:
        write_v2(self.root)
        (self.root / "layout.json").write_text("{oops", encoding="utf-8")
        opened = open_project(str(self.root))
        self.assertEqual(opened["layout"], {"version": 1, "nodes": {}, "views": {}})
        self.assertEqual(opened["layout_error"]["code"], "LAYOUT_INVALID")
        self.assertEqual(len(opened["layout_revision"]), 12)

    def test_v1_rejects_v2_only_methods(self) -> None:
        write_v1(self.root)
        with self.assertRaises(ServiceError) as raised:
            v2.blueprint_check(str(self.root))
        self.assertEqual(raised.exception.code, "UNSUPPORTED")

    def test_v2_check_returns_resolved_and_plan(self) -> None:
        write_v2(self.root)
        result = v2.blueprint_check(str(self.root))
        self.assertTrue(result["ok"], msg=result["diagnostics"])
        self.assertEqual(result["resolved"]["tasks"][0]["id"], "task/m/tick")
        self.assertEqual(result["plan"]["task_order"], ["task/m/tick"])
        self.assertIn("nodes", result["resolved"])
        self.assertIn("tasks", result["resolved"])

    def test_editor_resolve_does_not_check_or_scan_sources(self) -> None:
        write_v2(self.root)
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        model["components"].extend([
            {"id": "topic", "type": "event.topic", "props": {"name": "unfinished", "payload_type": "f32"}},
            {"id": "sensor", "type": "sensor.custom", "parent": "m"},
            {"id": "pub", "type": "event.publisher", "parent": "m", "props": {"topic_ref": "topic"}},
        ])
        original = copy.deepcopy(model)
        before = (self.root / "efw.json").read_bytes()
        with mock.patch.object(v2, "check_project", side_effect=AssertionError("unexpected check")), \
                mock.patch.object(v2, "_load_snapshot", side_effect=AssertionError("unexpected scan")), \
                mock.patch("efw_studio.compiler.resolve._Resolver._binding_status", side_effect=AssertionError("unexpected binding check")), \
                mock.patch("efw_studio.compiler.resolve._Resolver._assign_tasks", side_effect=AssertionError("unexpected tasks")):
            first = Service().dispatch("blueprint.resolve", {"path": str(self.root), "model": model})
            second = v2.blueprint_resolve(str(self.root), model)
        self.assertEqual(first, second)
        self.assertEqual(model, original)
        self.assertEqual((self.root / "efw.json").read_bytes(), before)
        self.assertFalse((self.root / "generated").exists())
        self.assertEqual(set(first), {"api_version", "resolved", "issues"})
        self.assertEqual(set(first["resolved"]), {"nodes"})
        self.assertEqual(first["issues"], [])
        nodes = {item["id"]: item for item in first["resolved"]["nodes"]}
        self.assertIn("publish_pub", [item["name"] for item in nodes["m"]["outputs"]])
        self.assertIn("publish_pub_payload", [item["name"] for item in nodes["m"]["outputs"]])
        self.assertNotIn("binding_status", nodes["sensor"])
        self.assertNotIn("task_id", nodes["tick"])
        self.assertNotIn("slot_id", nodes["sensor"]["outputs"][-1])

    def test_editor_resolve_tolerates_incomplete_containers(self) -> None:
        write_v2(self.root)
        for malformed in (None, [], "unfinished", 12):
            model = {
                "version": 2,
                "components": [None, {}, {"id": "m", "type": "module"},
                    {"id": "topic", "type": "event.topic", "props": malformed},
                    {"id": "sensor", "type": "sensor.custom", "parent": "m", "ports": malformed},
                    {"id": "pub", "type": "event.publisher", "parent": "m", "props": malformed}],
                "links": malformed, "types": malformed,
            }
            with self.subTest(malformed=malformed):
                result = v2.blueprint_resolve(str(self.root), model)
                self.assertEqual(len(result["resolved"]["nodes"]), 4)
        model["components"][4]["ports"] = {"outputs": [None, {}, {"name": "partial"}, {"name": "value", "value_type": "f32"}]}
        result = v2.blueprint_resolve(str(self.root), model)
        sensor = next(item for item in result["resolved"]["nodes"] if item["id"] == "sensor")
        self.assertEqual([item["name"] for item in sensor["outputs"]], ["done", "value"])

    def test_local_connection_ignores_unrelated_incomplete_graph(self) -> None:
        write_v2(self.root)
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        model["components"].extend([
            {"id": "topic", "type": "event.topic"},
            {"id": "sensor", "type": "sensor.custom", "parent": "m"},
            {"id": "pub", "type": "event.publisher", "parent": "m"},
        ])
        before = (self.root / "efw.json").read_bytes()
        with mock.patch.object(v2, "check_project", side_effect=AssertionError("unexpected check")), \
                mock.patch.object(v2, "_load_snapshot", side_effect=AssertionError("unexpected scan")):
            result = v2.connection_check(str(self.root), "tick", "tick", "pub", "run", model=model)
        self.assertTrue(result["ok"], result["diagnostics"])
        self.assertEqual(result["diagnostics"], [])
        self.assertEqual((self.root / "efw.json").read_bytes(), before)

    def test_local_connection_rejects_additional_existing_fan_in(self) -> None:
        write_v2(self.root)
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        model["components"].extend([
            {"id": "second", "type": "task.tick", "parent": "m"},
            {"id": "third", "type": "task.tick", "parent": "m"},
            {"id": "pub", "type": "event.publisher", "parent": "m"},
        ])
        model["links"] = [
            {"id": name, "kind": "connection", "channel": "event", "from": {"node": source, "port": "tick"}, "to": {"node": "pub", "port": "run"}}
            for name, source in (("first_link", "tick"), ("second_link", "second"))
        ]
        result = v2.connection_check(str(self.root), "third", "tick", "pub", "run", model=model)
        self.assertFalse(result["ok"])
        self.assertTrue(any(item["reason"] == "event-fan-in" for item in result["diagnostics"]))
        result = v2.connection_check(str(self.root), "tick", "tick", "pub", "run", id="first_link", model=model)
        self.assertFalse(result["ok"])
        self.assertTrue(any(item["reason"] == "duplicate-link-id" for item in result["diagnostics"]))

    def test_service_dispatch_exposes_v2_methods(self) -> None:
        write_v2(self.root)
        service = Service()
        capabilities = service.dispatch("service.capabilities")
        self.assertIn("generate.v2.commit", capabilities["methods"])
        checked = service.dispatch("blueprint.check", {"path": str(self.root)})
        self.assertTrue(checked["ok"], msg=checked["diagnostics"])
        preview = service.dispatch("generate.v2.preview", {"path": str(self.root)})
        self.assertTrue(preview["ok"], msg=preview["diagnostics"])
        commit = service.dispatch(
            "generate.v2.commit",
            {"path": str(self.root), "token": preview["token"], "operation_id": "rpc-op-1"},
        )
        self.assertTrue(commit["ok"])
        self.assertTrue((self.root / "generated" / "efw_app.c").is_file())
        with self.assertRaises(ServiceError):
            service.dispatch("blueprint.unknown", {})


if __name__ == "__main__":
    unittest.main()
