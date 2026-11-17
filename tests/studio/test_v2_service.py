"""Studio v2 适配层：能力、迁移预览/提交、只读检查与版本门禁。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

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
        self.assertIn("project.migrate.preview", result["methods"])
        self.assertIn("generate.v2.commit", result["methods"])
        self.assertIn("blueprint.connection.check", result["methods"])

    def test_v1_open_reports_legacy_mode(self) -> None:
        write_v1(self.root)
        opened = open_project(str(self.root))
        self.assertEqual(opened["model_version"], 1)
        self.assertEqual(opened["mode"], "legacy")
        self.assertEqual(opened["layout"], {"version": 1, "nodes": {}, "views": {}})
        self.assertEqual(opened["layout_revision"], "")
        self.assertFalse(opened["capabilities"]["layout"])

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
        self.assertEqual(opened["mode"], "v2")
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
        self.assertEqual(raised.exception.code, "NEEDS_MIGRATION")

    def test_migration_preview_and_commit(self) -> None:
        write_v1(self.root)
        preview = v2.migrate_preview(str(self.root))
        self.assertTrue(preview["ready"], msg=preview["diagnostics"])
        self.assertEqual(preview["model_version"], 1)
        applied = v2.migrate_commit(
            str(self.root), token=preview["token"], operation_id="studio-op-1"
        )
        self.assertEqual(applied["status"], "applied", msg=applied["diagnostics"])
        self.assertTrue(applied["backup"].startswith(".efw/backups/"))
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        self.assertEqual(model["version"], 2)
        self.assertEqual(open_project(str(self.root))["mode"], "v2")

    def test_v2_check_returns_resolved_and_plan(self) -> None:
        write_v2(self.root)
        result = v2.blueprint_check(str(self.root))
        self.assertTrue(result["ok"], msg=result["diagnostics"])
        self.assertEqual(result["model_version"], 2)
        self.assertEqual(result["resolved"]["tasks"][0]["id"], "task/m/tick")
        self.assertEqual(result["plan"]["task_order"], ["task/m/tick"])
        self.assertIn("nodes", result["resolved"])
        self.assertIn("tasks", result["resolved"])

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
