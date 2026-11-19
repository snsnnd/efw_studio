"""迁移预检：转换、阻断、只读与真实样本盘点。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.migration import plan_migration, scan_inventory

REPO = Path(__file__).resolve().parents[2]


def write_model(root: Path, model: dict) -> None:
    (root / "efw.json").write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")


def write_source(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    # 刻意用 CRLF 写入：Windows 工程常用格式，解析必须与换行符无关。
    path.write_bytes(content.replace("\n", "\r\n").encode("utf-8"))


def clean_model() -> dict:
    return {
        "version": 1,
        "name": "mig_ok",
        "tick_ms": 1,
        "platform": {"kind": "host"},
        "components": [
            {"id": "m", "type": "module", "source_dir": "src/m", "x": -10, "y": 20},
            {"id": "tick", "type": "task.tick", "parent": "m", "props": {"period_ms": 10}},
            {"id": "sensor", "type": "sensor.custom", "parent": "m", "props": {"read_fn": "read_value"}},
            {"id": "act", "type": "actuator.custom", "parent": "m", "props": {"write_fn": "write_value"}},
        ],
        "links": [
            {"from": "tick.tick", "to": "sensor.run"},
            {"from": "sensor.value", "to": "act.in"},
        ],
    }


CLEAN_SOURCE = """float read_value(void);
void write_value(float value);
float read_value(void) { return 1.0f; }
void write_value(float value) { (void)value; }
"""


def topic_model() -> dict:
    return {
        "version": 1,
        "name": "mig_topic",
        "tick_ms": 1,
        "components": [
            {"id": "m1", "type": "module", "source_dir": "src"},
            {"id": "t1", "type": "task.tick", "parent": "m1"},
            {"id": "pub", "type": "event.publisher", "parent": "m1", "props": {"topic": "bus"}},
            {"id": "m2", "type": "module", "source_dir": "src"},
            {"id": "t2", "type": "task.tick", "parent": "m2"},
            {"id": "sub", "type": "event.subscriber", "parent": "m2", "props": {"topic": "bus"}},
            {"id": "bus", "type": "event.topic", "props": {"topic": "bus", "payload_type": "void"}},
        ],
        "links": [
            {"from": "t1.tick", "to": "pub.in"},
            {"from": "t2.tick", "to": "sub.poll"},
        ],
    }


class MigrationDryRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_migrate_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_clean_project_becomes_ready(self) -> None:
        write_model(self.root, clean_model())
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)
        report = plan_migration(self.root)
        self.assertTrue(report.changed)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        self.assertTrue(report.check_ok)
        self.assertEqual(report.candidate["version"], 2)
        self.assertEqual(
            [item["id"] for item in report.candidate["components"]], ["act", "m", "sensor", "tick"]
        )
        self.assertEqual(report.layout["nodes"], {"m": {"x": -10, "y": 20}})
        links = {item["id"]: item for item in report.candidate["links"]}
        self.assertIn("connection_sensor_value__act_in", links)
        self.assertEqual(links["connection_tick_tick__sensor_run"]["channel"], "event")

    def test_v1_preset_keeps_type_and_run_binding(self) -> None:
        model = {
            "version": 1,
            "name": "mig_preset",
            "tick_ms": 1,
            "platform": {"kind": "host"},
            "components": [
                {"id": "m", "type": "module", "source_dir": "src/m"},
                {"id": "tick", "type": "task.tick", "parent": "m", "props": {"period_ms": 10}},
                {"id": "imu", "type": "sensor.imu", "parent": "m", "props": {"run_fn": "read_imu"}},
            ],
            "links": [{"from": "tick.tick", "to": "imu.run"}],
        }
        write_model(self.root, model)
        write_source(self.root, "src/m/code.c", "void read_imu(void);\nvoid read_imu(void) {}\n")
        report = plan_migration(self.root)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        imu = next(item for item in report.candidate["components"] if item["id"] == "imu")
        self.assertEqual(imu["type"], "sensor.imu")
        self.assertEqual(
            imu["bindings"]["run"],
            {"function": "read_imu", "args": [], "returns": {"kind": "void"}},
        )
        self.assertNotIn("unsupported-component-type", {item.reason for item in report.diagnostics})

    def context_binding_model(self) -> dict:
        return {
            "version": 1,
            "name": "mig_context",
            "tick_ms": 1,
            "platform": {"kind": "host"},
            "components": [
                {"id": "m", "type": "module", "source_dir": "src/m"},
                {"id": "tick", "type": "task.tick", "parent": "m", "props": {"period_ms": 10}},
                {"id": "sensor", "type": "sensor.custom", "parent": "m", "props": {"read_fn": "read_context"}},
            ],
            "links": [{"from": "tick.tick", "to": "sensor.run"}],
        }

    def context_binding_source(self) -> str:
        return """typedef struct { float scale; } SensorContext;
float read_context(SensorContext *ctx);
float read_context(SensorContext *ctx) { return ctx->scale; }
"""

    def test_binding_context_requires_explicit_declaration(self) -> None:
        write_model(self.root, self.context_binding_model())
        write_source(self.root, "src/m/code.c", self.context_binding_source())
        report = plan_migration(self.root)
        self.assertFalse(report.ready)
        self.assertIn("context-required", {item.reason for item in report.blockers})

    def test_binding_context_converts_with_explicit_type(self) -> None:
        write_model(self.root, self.context_binding_model())
        write_source(self.root, "src/m/code.c", self.context_binding_source())
        report = plan_migration(
            self.root, context={"c_type": "SensorContext", "header": "sensor.h"}
        )
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        sensor = next(item for item in report.candidate["components"] if item["id"] == "sensor")
        self.assertEqual(
            sensor["context"], {"c_type": "SensorContext", "header": "sensor.h"}
        )
        self.assertEqual(
            sensor["bindings"]["run"]["args"], [{"param": 0, "source": {"kind": "context"}}]
        )

    def test_binding_context_type_mismatch_blocks(self) -> None:
        write_model(self.root, self.context_binding_model())
        write_source(self.root, "src/m/code.c", self.context_binding_source())
        report = plan_migration(
            self.root, context={"c_type": "OtherContext", "header": "other.h"}
        )
        self.assertFalse(report.ready)
        self.assertIn("context-signature", {item.reason for item in report.blockers})

    def test_scale_moves_into_context_initial(self) -> None:
        model = self.context_binding_model()
        model["components"][2]["props"]["scale"] = 2.5
        write_model(self.root, model)
        write_source(self.root, "src/m/code.c", self.context_binding_source())
        write_source(self.root, "src/m/sensor.h", "typedef struct { float scale; } SensorContext;\n")
        report = plan_migration(
            self.root, context={"c_type": "SensorContext", "header": "sensor.h"}
        )
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        self.assertIn("prop-to-context-initial", {item.reason for item in report.diagnostics})
        sensor = next(item for item in report.candidate["components"] if item["id"] == "sensor")
        self.assertEqual(sensor["context"]["initial"], {"scale": 2.5})
        self.assertNotIn("props", sensor)

    def test_scale_without_context_stays_unsupported(self) -> None:
        model = self.context_binding_model()
        model["components"][2]["props"]["scale"] = 2.5
        write_model(self.root, model)
        write_source(self.root, "src/m/code.c", self.context_binding_source())
        report = plan_migration(self.root)
        self.assertIn("prop-unsupported", {item.reason for item in report.blockers})

    def test_dry_run_does_not_write(self) -> None:
        write_model(self.root, clean_model())
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)
        before = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        plan_migration(self.root)
        after = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(before, after)

    def test_layout_contains_empty_views(self) -> None:
        write_model(self.root, clean_model())
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)
        report = plan_migration(self.root)
        self.assertEqual(report.layout["views"], {})

    def test_token_is_stable_until_input_changes(self) -> None:
        write_model(self.root, clean_model())
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)
        first = plan_migration(self.root)
        second = plan_migration(self.root)
        self.assertEqual(first.token, second.token)
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE + "float extra(void) { return 2.0f; }\n")
        third = plan_migration(self.root)
        self.assertNotEqual(first.token, third.token)

    def test_empty_binding_and_missing_topic_block(self) -> None:
        model = clean_model()
        model["components"][2]["props"] = {"read_fn": ""}
        model["components"].append({"id": "pub", "type": "event.publisher", "parent": "m"})
        model["links"].append({"from": "tick.tick", "to": "pub.in"})
        write_model(self.root, model)
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)
        report = plan_migration(self.root)
        self.assertFalse(report.ready)
        reasons = {item.reason for item in report.blockers}
        self.assertIn("binding-empty", reasons)
        self.assertIn("topic-ref-missing", reasons)

    def test_root_nodes_are_wrapped_into_module(self) -> None:
        model = clean_model()
        for component in model["components"]:
            component.pop("parent", None)
        model["components"] = [item for item in model["components"] if item["type"] != "module"]
        for component in model["components"]:
            component.pop("source_dir", None)
        write_model(self.root, model)
        write_source(self.root, "src/code.c", CLEAN_SOURCE)
        report = plan_migration(self.root)
        wrapped = {item.reason for item in report.diagnostics}
        self.assertIn("module-wrapped", wrapped)
        modules = [item for item in report.candidate["components"] if item["type"] == "module"]
        self.assertEqual([item["id"] for item in modules], ["root_module"])
        self.assertEqual(modules[0]["source_dir"], "src")
        self.assertTrue(all(item.get("parent") == "root_module" for item in report.candidate["components"] if item["type"] != "module"))

    def record_hook_model(self) -> dict:
        return {
            "version": 1,
            "name": "mig_record",
            "tick_ms": 1,
            "components": [
                {"id": "m", "type": "module", "source_dir": "src/m"},
                {"id": "tick", "type": "task.tick", "parent": "m"},
                {
                    "id": "pub",
                    "type": "event.publisher",
                    "parent": "m",
                    "props": {
                        "topic": "bus",
                        "payload_type": "record",
                        "payload_c_type": "SensorSample",
                        "payload_c_header": "efw_messages.h",
                        "payload_publish_fn": "Efw_SensorSample_FromContext",
                    },
                },
                {
                    "id": "bus",
                    "type": "event.topic",
                    "props": {
                        "topic": "bus",
                        "payload_type": "record",
                        "payload_c_type": "SensorSample",
                        "payload_c_header": "efw_messages.h",
                    },
                },
            ],
            "links": [{"from": "tick.tick", "to": "pub.in"}],
        }

    def test_record_hooks_require_context(self) -> None:
        model = self.record_hook_model()
        model["machines"] = [{"id": "fsm", "initial": "idle", "states": [{"id": "idle"}]}]
        write_model(self.root, model)
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)
        report = plan_migration(self.root)
        self.assertFalse(report.ready)
        reasons = {item.reason for item in report.blockers}
        self.assertIn("context-accessor-required", reasons)
        self.assertIn("legacy-field", reasons)
        self.assertEqual(
            report.candidate["types"],
            [{"id": "sensor_sample", "c_type": "SensorSample", "header": "efw_messages.h"}],
        )
        topic = next(item for item in report.candidate["components"] if item["id"] == "bus")
        self.assertNotIn("hooks", topic)

    def test_record_hooks_convert_when_context_and_functions_verified(self) -> None:
        write_model(self.root, self.record_hook_model())
        write_source(
            self.root,
            "src/m/code.c",
            CLEAN_SOURCE
            + """typedef struct { int base; } SensorSample;
typedef struct { int base; } Ctx;
Ctx *Ctx_Global(void);
void Efw_SensorSample_FromContext(SensorSample *sample, const Ctx *context);
Ctx g_ctx = { 0 };
Ctx *Ctx_Global(void) { return &g_ctx; }
void Efw_SensorSample_FromContext(SensorSample *sample, const Ctx *context)
{
    sample->base += context->base;
}
""",
        )
        report = plan_migration(
            self.root,
            context={"c_type": "Ctx", "header": "ctx.h", "accessor": "Ctx_Global"},
        )
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        topic = next(item for item in report.candidate["components"] if item["id"] == "bus")
        self.assertEqual(
            topic["hooks"],
            {
                "publish": "Efw_SensorSample_FromContext",
                "context": {"c_type": "Ctx", "header": "ctx.h", "accessor": "Ctx_Global"},
            },
        )
        self.assertIn("hooks-converted", {item.reason for item in report.warnings})

    def test_topic_routes_are_synthesized_and_publisher_port_renamed(self) -> None:
        write_model(self.root, topic_model())
        write_source(self.root, "src/code.c", CLEAN_SOURCE)
        report = plan_migration(self.root)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        self.assertIn("topic-route-synthesized", {item.reason for item in report.warnings})
        links = {item["id"]: item for item in report.candidate["links"]}
        self.assertEqual(
            links["connection_t1_tick__pub_run"]["to"], {"node": "pub", "port": "run"}
        )
        self.assertIn("connection_m1_publish_pub__bus_pub", links)
        self.assertIn("connection_bus_sub__m2_subscribe_sub", links)

    def test_state_initial_is_normalized_and_links_are_transitions(self) -> None:
        model = {
            "version": 1,
            "name": "mig_state",
            "tick_ms": 1,
            "components": [
                {"id": "m", "type": "module", "source_dir": "src/m"},
                {"id": "tick", "type": "task.tick", "parent": "m"},
                {"id": "idle", "type": "state.state", "parent": "m", "props": {"machine": "main", "initial": "yes"}},
                {"id": "run", "type": "state.state", "parent": "m", "props": {"machine": "main", "initial": "no"}},
            ],
            "links": [{"from": "idle.run", "to": "run.enter"}],
        }
        write_model(self.root, model)
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)
        report = plan_migration(self.root)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        states = {item["id"]: item for item in report.candidate["components"]}
        self.assertIs(states["idle"]["props"]["initial"], True)
        self.assertIs(states["run"]["props"]["initial"], False)
        self.assertEqual(report.candidate["links"][0]["kind"], "transition")
        self.assertEqual(report.candidate["links"][0]["priority"], 0)
        self.assertIn("initial-normalized", {item.reason for item in report.warnings})
        self.assertIn("state-priority-defaulted", {item.reason for item in report.warnings})

    def test_v2_model_is_unchanged(self) -> None:
        report = plan_migration(REPO / "schemas" / "fixtures" / "sensor_demo_project")
        self.assertFalse(report.changed)
        self.assertTrue(report.ready)
        self.assertIsNone(report.candidate)


class InventoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_inventory_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_scan_classifies_blueprints_and_cli_projects(self) -> None:
        v1 = self.root / "v1"
        v1.mkdir()
        write_model(v1, clean_model())
        write_source(v1, "src/m/code.c", CLEAN_SOURCE)
        v2 = self.root / "v2"
        v2.mkdir()
        (v2 / "efw.json").write_bytes(
            (REPO / "schemas" / "fixtures" / "sensor_demo.efw.json").read_bytes()
        )
        cli = self.root / "cli"
        cli.mkdir()
        (cli / "efw.project.json").write_text("{}", encoding="utf-8")

        data = scan_inventory(self.root)
        self.assertEqual(data["totals"]["blueprints"], 2)
        self.assertEqual(data["totals"]["version_1"], 1)
        self.assertEqual(data["totals"]["version_2"], 1)
        self.assertEqual(data["totals"]["ready"], 2)
        self.assertEqual(data["totals"]["cli_projects"], 1)
        self.assertEqual(data["cli_projects"][0]["path"], "cli")

    def test_real_examples_are_scanned(self) -> None:
        data = scan_inventory(REPO / "examples")
        paths = {item["path"] for item in data["blueprints"]}
        self.assertIn("blink_demo", paths)
        self.assertIn("component_binding_demo", paths)
        self.assertIn("zhixianxunji/mishiduobao_f103", paths)
        self.assertEqual(data["totals"]["version_1"], 0)
        self.assertGreaterEqual(data["totals"]["version_2"], 4)
        self.assertGreaterEqual(data["totals"]["ready"], 4)
        self.assertEqual([item["path"] for item in data["cli_projects"]], [])
        zhixian = next(item for item in data["blueprints"] if item["path"].startswith("zhixianxunji"))
        self.assertTrue(zhixian["ready"])
        self.assertGreater(zhixian["capabilities"]["record_topics"], 0)


if __name__ == "__main__":
    unittest.main()
