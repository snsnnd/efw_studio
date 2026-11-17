"""layout.json：缺失、损坏、过期节点与保存校验。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.studio.layout import LayoutError, empty_layout, read_layout, validate_for_save

MODEL = {
    "version": 2,
    "components": [
        {"id": "m", "type": "module"},
        {"id": "sensor", "type": "sensor.custom"},
    ],
}


class LayoutReadTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_layout_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write(self, value: object) -> None:
        (self.root / "layout.json").write_text(json.dumps(value), encoding="utf-8")

    def test_missing_layout_is_empty(self) -> None:
        result = read_layout(self.root, MODEL)
        self.assertEqual(result.data, empty_layout())
        self.assertEqual(result.revision, "")
        self.assertIsNone(result.error)
        self.assertEqual(result.warnings, ())

    def test_valid_layout_round_trip(self) -> None:
        value = {
            "version": 1,
            "nodes": {"sensor": {"x": -10, "y": 20, "collapsed": True}},
            "views": {"m": {"tx": 4, "ty": 5, "scale": 1.5}},
        }
        self.write(value)
        result = read_layout(self.root, MODEL)
        self.assertIsNone(result.error)
        self.assertEqual(result.warnings, ())
        self.assertEqual(result.data, value)
        self.assertEqual(len(result.revision), 12)

    def test_invalid_json_returns_error_and_empty_layout(self) -> None:
        (self.root / "layout.json").write_text("{oops", encoding="utf-8")
        result = read_layout(self.root, MODEL)
        self.assertEqual(result.error["code"], "LAYOUT_INVALID")
        self.assertEqual(result.data, empty_layout())
        self.assertEqual(len(result.revision), 12)

    def test_wrong_version_is_error(self) -> None:
        self.write({"version": 2, "nodes": {}, "views": {}})
        self.assertEqual(read_layout(self.root, MODEL).error["code"], "LAYOUT_INVALID")

    def test_unknown_and_invalid_nodes_are_warnings(self) -> None:
        self.write(
            {
                "version": 1,
                "nodes": {
                    "sensor": {"x": 1, "y": 2},
                    "ghost": {"x": 3, "y": 4},
                    "m": {"x": float("nan"), "y": 0},
                    "extra": {"x": 0, "y": 0, "z": 1},
                },
                "views": {"sensor": {"tx": 0, "ty": 0, "scale": 1}},
            }
        )
        result = read_layout(self.root, MODEL)
        self.assertIsNone(result.error)
        self.assertEqual(result.data["nodes"], {"sensor": {"x": 1.0, "y": 2.0}})
        reasons = {item["code"] for item in result.warnings}
        self.assertEqual(
            reasons,
            {"LAYOUT_NODE_UNKNOWN", "LAYOUT_NODE_INVALID", "LAYOUT_VIEW_UNKNOWN"},
        )


class LayoutSaveValidationTest(unittest.TestCase):
    def test_valid_layout_is_accepted(self) -> None:
        value = {
            "version": 1,
            "nodes": {"sensor": {"x": 1, "y": 2}},
            "views": {"m": {"tx": 0, "ty": 0, "scale": 1}},
        }
        self.assertEqual(validate_for_save(value, MODEL), value)

    def test_unknown_node_is_rejected(self) -> None:
        with self.assertRaises(LayoutError):
            validate_for_save(
                {"version": 1, "nodes": {"ghost": {"x": 0, "y": 0}}, "views": {}},
                MODEL,
            )

    def test_unknown_field_is_rejected(self) -> None:
        with self.assertRaises(LayoutError):
            validate_for_save(
                {"version": 1, "nodes": {"sensor": {"x": 0, "y": 0, "z": 1}}, "views": {}},
                MODEL,
            )

    def test_scale_out_of_range_is_rejected(self) -> None:
        with self.assertRaises(LayoutError):
            validate_for_save(
                {"version": 1, "nodes": {}, "views": {"m": {"tx": 0, "ty": 0, "scale": 9}}},
                MODEL,
            )


if __name__ == "__main__":
    unittest.main()
