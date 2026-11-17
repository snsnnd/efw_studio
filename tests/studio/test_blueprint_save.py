"""blueprint.save：双 revision、layout、未知字段与分析失败不回滚。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.fsutil import ServiceError, revision_of
from efw_studio.studio import v2

BASE = {
    "version": 2,
    "name": "save_v2",
    "tick_ms": 1,
    "platform": {"kind": "host", "profile": "host_default"},
    "components": [
        {"id": "m", "type": "module", "source_dir": "src"},
        {"id": "tick", "type": "task.tick", "parent": "m"},
    ],
    "links": [],
}
LAYOUT = {"version": 1, "nodes": {}, "views": {}}


class BlueprintSaveTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_save_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "src").mkdir()
        (self.root / "efw.json").write_text(json.dumps(BASE, indent=2), encoding="utf-8")
        self.model_revision = revision_of((self.root / "efw.json").read_bytes())

    def payload(self, **overrides) -> dict:
        model = json.loads(json.dumps(BASE))
        model.update(overrides.pop("model", {}))
        return {"operation_id": "save-op-1", "model": model, **overrides}

    def test_save_model_and_layout(self) -> None:
        payload = self.payload(
            model={"tick_ms": 2},
            layout=LAYOUT,
            revisions={"model": self.model_revision, "layout": ""},
        )
        result = v2.blueprint_save(str(self.root), **payload)
        self.assertTrue(result["saved"])
        self.assertEqual(result["revisions"]["efw.json"], revision_of((self.root / "efw.json").read_bytes()))
        self.assertTrue((self.root / "layout.json").is_file())
        self.assertEqual(json.loads((self.root / "efw.json").read_text(encoding="utf-8"))["tick_ms"], 2)

    def test_unknown_fields_are_preserved(self) -> None:
        payload = self.payload(
            model={"mystery": {"x": 1}},
            revisions={"model": self.model_revision},
        )
        result = v2.blueprint_save(str(self.root), **payload)
        self.assertTrue(result["saved"])
        saved = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["mystery"], {"x": 1})
        self.assertFalse(result["analysis"]["ok"])

    def test_any_revision_conflict_writes_nothing(self) -> None:
        with self.assertRaises(ServiceError) as raised:
            v2.blueprint_save(
                str(self.root),
                operation_id="save-op-2",
                model=BASE,
                layout=LAYOUT,
                revisions={"model": "stale", "layout": ""},
            )
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertFalse((self.root / "layout.json").exists())
        self.assertEqual(json.loads((self.root / "efw.json").read_text(encoding="utf-8")), BASE)

    def test_replay_returns_saved_revisions(self) -> None:
        payload = self.payload(revisions={"model": self.model_revision})
        first = v2.blueprint_save(str(self.root), **payload)
        second = v2.blueprint_save(str(self.root), **payload)
        self.assertTrue(first["saved"])
        self.assertTrue(second["saved"])
        self.assertTrue(second["replayed"])
        self.assertEqual(second["revisions"], first["revisions"])

    def test_invalid_layout_is_rejected(self) -> None:
        with self.assertRaises(ServiceError) as raised:
            v2.blueprint_save(
                str(self.root),
                operation_id="save-op-3",
                model=BASE,
                layout={"version": 1, "nodes": {"ghost": {"x": 0, "y": 0}}, "views": {}},
                revisions={"model": self.model_revision, "layout": ""},
            )
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        self.assertFalse((self.root / "layout.json").exists())

    def test_analysis_failure_does_not_rollback(self) -> None:
        payload = self.payload(model={"tick_ms": 3}, revisions={"model": self.model_revision})
        with mock.patch.object(
            v2,
            "blueprint_check",
            side_effect=ServiceError("BAD_MODEL", "index unavailable"),
        ):
            result = v2.blueprint_save(str(self.root), **payload)
        self.assertTrue(result["saved"])
        self.assertIsNone(result["analysis"])
        self.assertEqual(result["analysis_error"]["code"], "BAD_MODEL")
        saved = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["tick_ms"], 3)


if __name__ == "__main__":
    unittest.main()
