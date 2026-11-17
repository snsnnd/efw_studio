"""blueprint.connection.check：候选连线只读校验，不写盘。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.fsutil import ServiceError
from efw_studio.studio import v2

V2_BASE = {
    "version": 2,
    "name": "connection_v2",
    "tick_ms": 1,
    "platform": {"kind": "host", "profile": "host_default"},
    "components": [
        {"id": "m", "type": "module", "source_dir": "src"},
        {"id": "tick", "type": "task.tick", "parent": "m"},
        {
            "id": "src",
            "type": "sensor.custom",
            "parent": "m",
            "ports": {"inputs": [], "outputs": [{"name": "value", "value_type": "f32"}]},
            "bindings": {
                "run": {"function": "read_src", "args": [], "returns": {"kind": "value", "port": "value"}}
            },
        },
        {
            "id": "sink",
            "type": "processor.custom",
            "parent": "m",
            "ports": {"inputs": [{"name": "in", "value_type": "f32"}], "outputs": []},
            "bindings": {
                "run": {
                    "function": "consume",
                    "args": [{"param": 0, "source": {"kind": "port", "name": "in"}}],
                    "returns": {"kind": "void"},
                }
            },
        },
        {
            "id": "pub",
            "type": "event.publisher",
            "parent": "m",
            "props": {"topic_ref": "bus"},
        },
        {
            "id": "bus",
            "type": "event.topic",
            "props": {"name": "bus", "mode": "latest", "payload_type": "f32"},
        },
    ],
    "links": [
        {
            "id": "route_pub",
            "kind": "connection",
            "channel": "event",
            "from": {"node": "m", "port": "publish_pub"},
            "to": {"node": "bus", "port": "pub"},
        },
        {
            "id": "route_pub_payload",
            "kind": "connection",
            "channel": "data",
            "read": "current",
            "from": {"node": "m", "port": "publish_pub_payload"},
            "to": {"node": "bus", "port": "payload"},
        },
        {
            "id": "data_in",
            "kind": "connection",
            "channel": "data",
            "read": "current",
            "from": {"node": "src", "port": "value"},
            "to": {"node": "sink", "port": "in"},
        },
    ],
}


class ConnectionCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_link_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "src").mkdir()
        self.write(V2_BASE)

    def write(self, model: dict) -> None:
        (self.root / "efw.json").write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")

    def check(self, **overrides):
        params = {"from_node": "tick", "from_port": "tick", "to_node": "pub", "to_port": "run"}
        params.update(overrides)
        return v2.connection_check(str(self.root), **params)

    def test_valid_event_link(self) -> None:
        result = self.check()
        self.assertTrue(result["ok"], msg=result["diagnostics"])
        self.assertEqual(result["channel"], "event")
        self.assertEqual(result["link"]["kind"], "connection")
        self.assertNotIn("read", result["link"])
        self.assertEqual(result["from"]["name"], "tick")
        self.assertEqual(result["diagnostics"], [])

    def test_valid_data_link_marks_read_current(self) -> None:
        self.write(
            {
                **V2_BASE,
                "links": [link for link in V2_BASE["links"] if link["id"] != "data_in"],
            }
        )
        result = self.check(from_node="src", from_port="value", to_node="sink", to_port="in")
        self.assertTrue(result["ok"], msg=result["diagnostics"])
        self.assertEqual(result["channel"], "data")
        self.assertEqual(result["link"]["read"], "current")

    def test_unknown_source_port_is_reported_and_not_written(self) -> None:
        before = (self.root / "efw.json").read_bytes()
        result = self.check(from_node="ghost", from_port="run")
        self.assertFalse(result["ok"])
        self.assertTrue(any(item["code"] == "EFW0300" for item in result["diagnostics"]))
        self.assertEqual((self.root / "efw.json").read_bytes(), before)
        self.assertFalse((self.root / "layout.json").exists())

    def test_channel_mismatch_is_reported(self) -> None:
        result = self.check(from_node="tick", from_port="tick", channel="event")
        # tick.tick 是 event，目标 pub.run 也是 event；改连 data 输入应报通道不符。
        mismatch = self.check(from_node="tick", from_port="tick", to_node="sink", to_port="in", channel="event")
        self.assertTrue(result["ok"], msg=result["diagnostics"])
        self.assertFalse(mismatch["ok"])
        self.assertTrue(any(item["code"] == "EFW0300" for item in mismatch["diagnostics"]))

    def test_data_fan_in_is_reported(self) -> None:
        model = json.loads(json.dumps(V2_BASE))
        model["components"].append(
            {
                "id": "src2",
                "type": "sensor.custom",
                "parent": "m",
                "ports": {"inputs": [], "outputs": [{"name": "value", "value_type": "f32"}]},
                "bindings": {
                    "run": {"function": "read_src2", "args": [], "returns": {"kind": "value", "port": "value"}}
                },
            }
        )
        self.write(model)
        result = self.check(from_node="src2", from_port="value", to_node="sink", to_port="in")
        self.assertFalse(result["ok"])
        self.assertTrue(any(item["code"] == "EFW0302" for item in result["diagnostics"]))

    def test_duplicate_link_is_reported(self) -> None:
        result = self.check(from_node="src", from_port="value", to_node="sink", to_port="in")
        self.assertFalse(result["ok"])
        self.assertTrue(any(item["code"] == "EFW0302" for item in result["diagnostics"]))

    def test_draft_model_is_used_instead_of_disk(self) -> None:
        self.write(
            {
                **V2_BASE,
                "components": [
                    {"id": "m", "type": "module", "source_dir": "src"},
                    {"id": "tick", "type": "task.tick", "parent": "m"},
                ],
                "links": [],
            }
        )
        result = self.check(model=V2_BASE)
        self.assertTrue(result["ok"], msg=result["diagnostics"])
        self.assertEqual(result["to"]["name"], "run")

    def test_v1_project_is_rejected(self) -> None:
        self.write({"version": 1, "name": "v1", "components": [], "links": []})
        with self.assertRaises(ServiceError) as raised:
            self.check()
        self.assertEqual(raised.exception.code, "NEEDS_MIGRATION")

    def test_invalid_parameters_are_rejected(self) -> None:
        with self.assertRaises(ServiceError) as raised:
            self.check(channel="wire")
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        with self.assertRaises(ServiceError) as raised:
            self.check(from_port="")
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        with self.assertRaises(ServiceError) as raised:
            self.check(model={"version": 1, "components": []})
        self.assertEqual(raised.exception.code, "BAD_PARAMS")


if __name__ == "__main__":
    unittest.main()
