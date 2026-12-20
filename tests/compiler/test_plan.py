"""执行计划正反例：稳定拓扑、门控、previous、归属与资源报告。"""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from efw_studio.compiler.registry import load_registry
from efw_studio.compiler.resolve import resolve_model
from efw_studio.compiler.schedule import build_plan
from efw_studio.compiler.schema import validate_execution_plan

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "schemas" / "fixtures" / "sensor_demo.efw.json"
TOPIC_FIXTURE = REPO / "schemas" / "fixtures" / "topic_latest_project" / "efw.json"
STATE_FIXTURE = REPO / "schemas" / "fixtures" / "state_demo_project" / "efw.json"
LIFECYCLE_FIXTURE = REPO / "schemas" / "fixtures" / "lifecycle_demo_project" / "efw.json"
REGISTRY, REGISTRY_DIAGNOSTICS = load_registry()
FINGERPRINT = "0" * 64


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def plan_for(model: dict):
    resolved = resolve_model(model, REGISTRY)
    plan, diagnostics = build_plan(resolved.graph, FINGERPRINT)
    return plan, diagnostics, resolved.diagnostics


def reasons(diagnostics) -> list[str]:
    return [item.reason for item in diagnostics]


def binding(function: str, args: list | None = None, returns: dict | None = None) -> dict:
    return {
        "function": function,
        "args": args or [],
        "returns": returns or {"kind": "void"},
    }


def loop_model() -> dict:
    """两个处理器互为 current 数据输入，形成即时依赖环。"""
    return {
        "version": 2,
        "name": "loop",
        "tick_ms": 1,
        "platform": {"kind": "host", "profile": "host_default"},
        "components": [
            {"id": "loop_mod", "type": "module", "source_dir": "src/loop"},
            {"id": "tick", "type": "task.tick", "parent": "loop_mod"},
            {"id": "p1", "type": "processor.custom", "parent": "loop_mod", "bindings": {"run": binding("f1")}},
            {"id": "p2", "type": "processor.custom", "parent": "loop_mod", "bindings": {"run": binding("f2")}},
        ],
        "links": [
            {
                "id": "l_tick",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "tick", "port": "tick"},
                "to": {"node": "p1", "port": "run"},
            },
            {
                "id": "l_p1",
                "kind": "connection",
                "channel": "data",
                "read": "current",
                "from": {"node": "p1", "port": "out"},
                "to": {"node": "p2", "port": "in"},
            },
            {
                "id": "l_p2",
                "kind": "connection",
                "channel": "data",
                "read": "current",
                "from": {"node": "p2", "port": "out"},
                "to": {"node": "p1", "port": "in"},
            },
        ],
    }


class ModuleOrderedTasksTest(unittest.TestCase):
    def test_tick_order_follows_module_init_after(self) -> None:
        model = {
            "version": 2,
            "name": "module_order",
            "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "components": [
                {"id": "z_producer", "type": "module", "source_dir": "src/z_producer"},
                {"id": "z_tick", "type": "task.tick", "parent": "z_producer", "props": {"period_ms": 10}},
                {"id": "a_consumer", "type": "module", "source_dir": "src/a_consumer", "init_after": ["z_producer"]},
                {"id": "a_tick", "type": "task.tick", "parent": "a_consumer", "props": {"period_ms": 10}},
            ],
            "links": [],
        }
        plan, diagnostics, resolve_diagnostics = plan_for(model)
        self.assertEqual((*resolve_diagnostics, *diagnostics), ())
        self.assertEqual(
            plan["task_order"],
            ["task/z_producer/z_tick", "task/a_consumer/a_tick"],
        )
        self.assertEqual([task["module"] for task in plan["tasks"]], ["z_producer", "a_consumer"])


class SensorDemoPlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertEqual(REGISTRY_DIAGNOSTICS, ())
        self.plan, self.diagnostics, self.resolve_diagnostics = plan_for(fixture())

    def test_plan_is_clean_and_schema_valid(self) -> None:
        self.assertEqual(self.resolve_diagnostics, ())
        self.assertEqual(self.diagnostics, ())
        self.assertEqual(validate_execution_plan(self.plan), ())

    def test_task_order_and_entry(self) -> None:
        self.assertEqual(self.plan["task_order"], ["task/sensing/sample_tick"])
        task = self.plan["tasks"][0]
        self.assertEqual(task["entry"], {"node": "sample_tick", "port": "tick"})
        self.assertEqual(task["config"]["period_ms"], 10)
        self.assertEqual(task["previous_captures"], [])
        self.assertEqual(task["inboxes"], [])
        self.assertEqual(task["state_regions"], [])

    def test_steps_follow_dependency_order(self) -> None:
        task = self.plan["tasks"][0]
        self.assertEqual([step["id"] for step in task["steps"]], ["step/sensor", "step/output"])

    def test_sensor_step_gate_and_success_event(self) -> None:
        step = self.plan["tasks"][0]["steps"][0]
        self.assertEqual(step["gate"], {"kind": "event", "source": {"node": "sample_tick", "port": "tick"}})
        self.assertEqual(step["inputs"], [])
        self.assertEqual(step["outputs"], ["slot/sensor/value"])
        self.assertEqual(step["success_event"], {"node": "sensor", "port": "done"})
        self.assertEqual(step["op"], {"kind": "call", "binding_phase": "run"})

    def test_output_step_waits_for_current_slot(self) -> None:
        step = self.plan["tasks"][0]["steps"][1]
        self.assertEqual(step["gate"], {"kind": "any_current", "slot_ids": ["slot/sensor/value"]})
        self.assertEqual(
            step["inputs"],
            [{"port": "in", "slot_id": "slot/sensor/value", "read": "current"}],
        )

    def test_initialization_is_reverse_ordered_for_shutdown(self) -> None:
        initialization = self.plan["initialization"]
        self.assertEqual(initialization["module_order"], ["sensing"])
        self.assertEqual(initialization["modules"][0]["binding_order"], ["sensor", "output"])
        self.assertIsNone(initialization["modules"][0]["task_init"])
        self.assertEqual(self.plan["shutdown"], ["sensing/output", "sensing/sensor"])

    def test_resources_count_slots(self) -> None:
        self.assertEqual(
            self.plan["resources"],
            {
                "known_payload_bytes": 4,
                "unknown_items": [],
                "task_count": 1,
                "slot_count": 1,
                "channel_count": 0,
                "context_count": 0,
            },
        )

    def test_array_order_does_not_change_plan(self) -> None:
        model = fixture()
        model["components"].reverse()
        model["links"].reverse()
        plan, diagnostics, _ = plan_for(model)
        self.assertEqual(diagnostics, ())
        self.assertEqual(plan, self.plan)


def branch_model() -> dict:
    """logic.if 两个互斥出口，condition 来自 bool 数据输出。"""
    return {
        "version": 2,
        "name": "branch",
        "tick_ms": 1,
        "platform": {"kind": "host", "profile": "host_default"},
        "components": [
            {"id": "m", "type": "module", "source_dir": "src/m"},
            {"id": "tick", "type": "task.tick", "parent": "m"},
            {
                "id": "flag",
                "type": "sensor.custom",
                "parent": "m",
                "ports": {"inputs": [], "outputs": [{"name": "flag", "value_type": "bool"}]},
                "bindings": {"run": binding("read_flag", returns={"kind": "value", "port": "flag"})},
            },
            {"id": "gate", "type": "logic.if", "parent": "m"},
            {
                "id": "no",
                "type": "processor.custom",
                "parent": "m",
                "ports": {"inputs": [], "outputs": []},
                "bindings": {"run": binding("record_false")},
            },
            {
                "id": "yes",
                "type": "processor.custom",
                "parent": "m",
                "ports": {"inputs": [], "outputs": []},
                "bindings": {"run": binding("record_true")},
            },
        ],
        "links": [
            {
                "id": "l_tick_flag",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "tick", "port": "tick"},
                "to": {"node": "flag", "port": "run"},
            },
            {
                "id": "l_tick_gate",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "tick", "port": "tick"},
                "to": {"node": "gate", "port": "run"},
            },
            {
                "id": "l_flag_gate",
                "kind": "connection",
                "channel": "data",
                "read": "current",
                "from": {"node": "flag", "port": "flag"},
                "to": {"node": "gate", "port": "condition"},
            },
            {
                "id": "l_gate_yes",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "gate", "port": "true"},
                "to": {"node": "yes", "port": "run"},
            },
            {
                "id": "l_gate_no",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "gate", "port": "false"},
                "to": {"node": "no", "port": "run"},
            },
        ],
    }


class BranchPlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertEqual(REGISTRY_DIAGNOSTICS, ())
        self.plan, self.diagnostics, self.resolve_diagnostics = plan_for(branch_model())

    def test_plan_is_clean_and_schema_valid(self) -> None:
        self.assertEqual(self.resolve_diagnostics, ())
        self.assertEqual(self.diagnostics, ())
        self.assertEqual(validate_execution_plan(self.plan), ())

    def test_branch_step_has_no_success_event(self) -> None:
        steps = {step["id"]: step for step in self.plan["tasks"][0]["steps"]}
        gate = steps["step/gate"]
        self.assertEqual(
            gate["op"],
            {
                "kind": "branch",
                "condition_port": "condition",
                "on_true": {"node": "gate", "port": "true"},
                "on_false": {"node": "gate", "port": "false"},
            },
        )
        self.assertIsNone(gate["success_event"])
        self.assertEqual(gate["gate"], {"kind": "event", "source": {"node": "tick", "port": "tick"}})
        self.assertEqual(
            gate["inputs"], [{"port": "condition", "slot_id": "slot/flag/flag", "read": "current"}]
        )

    def test_branches_are_gated_by_exclusive_tokens(self) -> None:
        steps = {step["id"]: step for step in self.plan["tasks"][0]["steps"]}
        self.assertEqual(
            steps["step/yes"]["gate"], {"kind": "event", "source": {"node": "gate", "port": "true"}}
        )
        self.assertEqual(
            steps["step/no"]["gate"], {"kind": "event", "source": {"node": "gate", "port": "false"}}
        )

    def test_condition_producer_runs_before_branch(self) -> None:
        order = [step["id"] for step in self.plan["tasks"][0]["steps"]]
        self.assertLess(order.index("step/flag"), order.index("step/gate"))
        self.assertLess(order.index("step/gate"), order.index("step/no"))
        self.assertLess(order.index("step/gate"), order.index("step/yes"))


class TopicPlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertEqual(REGISTRY_DIAGNOSTICS, ())
        model = json.loads(TOPIC_FIXTURE.read_text(encoding="utf-8"))
        self.plan, self.diagnostics, self.resolve_diagnostics = plan_for(model)

    def test_topic_plan_is_clean_and_schema_valid(self) -> None:
        self.assertEqual(self.resolve_diagnostics, ())
        self.assertEqual(self.diagnostics, ())
        self.assertEqual(validate_execution_plan(self.plan), ())

    def test_publish_and_poll_steps(self) -> None:
        tasks = {task["id"]: task for task in self.plan["tasks"]}
        publisher = {step["node_id"]: step for step in tasks["task/am_pub/pub_tick"]["steps"]}
        self.assertEqual(publisher["pub"]["op"], {"kind": "publish", "topic_id": "latest_bus"})
        self.assertEqual(
            publisher["pub"]["inputs"], [{"port": "payload", "slot_id": "slot/counter/value", "read": "current"}]
        )
        subscriber = {step["node_id"]: step for step in tasks["task/bm_sub/sub_tick"]["steps"]}
        self.assertEqual(
            subscriber["sub"]["op"],
            {"kind": "poll", "topic_id": "latest_bus", "inbox_id": "inbox/sub"},
        )
        self.assertEqual(subscriber["sub"]["outputs"], ["slot/sub/payload"])
        self.assertEqual(tasks["task/bm_sub/sub_tick"]["inboxes"], [
            {"id": "inbox/sub", "subscriber_id": "sub", "topic_id": "latest_bus"}
        ])

    def test_channel_descriptor_uses_topic_mode(self) -> None:
        self.assertEqual(
            self.plan["channels"],
            [
                {
                    "id": "latest_bus",
                    "name": "latest",
                    "mode": "latest",
                    "payload_type": "f32",
                    "publisher": "am_pub",
                    "subscribers": ["bm_sub"],
                    "capacity": 1,
                    "overflow": None,
                }
            ],
        )
        self.assertEqual(self.plan["resources"]["channel_count"], 1)


class RecordPlanTest(unittest.TestCase):
    def test_record_topic_plan_is_schema_valid(self) -> None:
        model = json.loads(
            (REPO / "schemas" / "fixtures" / "record_flow_project" / "efw.json").read_text(encoding="utf-8")
        )
        plan, diagnostics, resolve_diagnostics = plan_for(model)
        self.assertEqual(resolve_diagnostics, ())
        self.assertEqual(diagnostics, ())
        self.assertEqual(validate_execution_plan(plan), ())
        self.assertEqual(plan["channels"][0]["payload_type"], "record:sample")
        self.assertEqual(plan["channels"][0]["capacity"], 1)
        self.assertIn("bus", plan["resources"]["unknown_items"])

    def test_queue_depth_accepts_256(self) -> None:
        model = json.loads(
            (REPO / "schemas" / "fixtures" / "topic_queue_project" / "efw.json").read_text(encoding="utf-8")
        )
        topic = next(item for item in model["components"] if item["type"] == "event.topic")
        topic["props"]["queue_depth"] = 256
        plan, diagnostics, resolve_diagnostics = plan_for(model)
        self.assertEqual(resolve_diagnostics, ())
        self.assertEqual(diagnostics, ())
        self.assertEqual(validate_execution_plan(plan), ())
        self.assertEqual(plan["channels"][0]["capacity"], 256)


class StatePlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertEqual(REGISTRY_DIAGNOSTICS, ())
        model = json.loads(STATE_FIXTURE.read_text(encoding="utf-8"))
        self.plan, self.diagnostics, self.resolve_diagnostics = plan_for(model)

    def test_state_plan_is_clean_and_schema_valid(self) -> None:
        self.assertEqual(self.resolve_diagnostics, ())
        self.assertEqual(self.diagnostics, ())
        self.assertEqual(validate_execution_plan(self.plan), ())
        task = self.plan["tasks"][0]
        self.assertEqual(task["steps"], [])

    def test_region_folds_branch_paths_and_sorts_priority(self) -> None:
        region = self.plan["tasks"][0]["state_regions"][0]
        self.assertEqual(region["id"], "machine/fsm/main")
        self.assertEqual(region["initial_state"], "idle")
        self.assertEqual(region["states"], ["idle", "running", "stopped"])
        self.assertEqual(region["events"], ["reset", "start", "stop"])
        self.assertEqual(
            [(item["id"], item["from"], item["to"], item["event"], item["priority"])
             for item in region["transitions"]],
            [
                ("l_stopped_run", "stopped", "running", None, 0),
                ("l_run_stop", "running", "stopped", "stop", 1),
                ("l_start_true", "idle", "running", "start", 1),
                ("l_run_reset", "running", "idle", "reset", 2),
                ("l_start_false", "idle", "idle", None, 2),
            ],
        )


class LifecyclePlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertEqual(REGISTRY_DIAGNOSTICS, ())
        model = json.loads(LIFECYCLE_FIXTURE.read_text(encoding="utf-8"))
        self.plan, self.diagnostics, self.resolve_diagnostics = plan_for(model)

    def test_module_init_after_orders_initialization(self) -> None:
        self.assertEqual(self.resolve_diagnostics, ())
        self.assertEqual(self.diagnostics, ())
        initialization = self.plan["initialization"]
        self.assertEqual(initialization["module_order"], ["zzz_mod", "aaa_mod"])
        self.assertEqual([item["module"] for item in initialization["modules"]], ["zzz_mod", "aaa_mod"])
        self.assertEqual(initialization["modules"][0]["task_init"]["id"], "init/zzz_mod/z_boot")
        self.assertEqual(initialization["modules"][0]["binding_order"], ["sa", "z_boot_action"])
        self.assertEqual(self.plan["shutdown"], ["aaa_mod/sb", "aaa_mod/a_boot_action", "zzz_mod/z_boot_action", "zzz_mod/sa"])
        self.assertEqual(validate_execution_plan(self.plan), ())


class PlanDiagnosticsTest(unittest.TestCase):
    def test_cycle_reports(self) -> None:
        plan, diagnostics, _ = plan_for(loop_model())
        self.assertIsNone(plan)
        self.assertEqual(reasons(diagnostics), ["dependency-cycle"])
        self.assertEqual(diagnostics[0].code, "EFW0320")

    def test_previous_read_breaks_cycle(self) -> None:
        model = loop_model()
        for link in model["links"]:
            if link["id"] == "l_p2":
                link["read"] = "previous"
        plan, diagnostics, _ = plan_for(model)
        self.assertEqual(diagnostics, ())
        task = plan["tasks"][0]
        self.assertEqual(task["previous_captures"], ["slot/p2/out"])
        self.assertEqual(
            [step["id"] for step in task["steps"]],
            ["step/p1", "step/p2"],
        )
        p1 = task["steps"][0]
        self.assertEqual(p1["inputs"], [{"port": "in", "slot_id": "slot/p2/out", "read": "previous"}])
        self.assertEqual(p1["gate"], {"kind": "event", "source": {"node": "tick", "port": "tick"}})

    def test_required_input_missing(self) -> None:
        model = fixture()
        model["links"] = [link for link in model["links"] if link["id"] != "l_sensor_output"]
        model["links"].append(
            {
                "id": "l_tick_output",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "sample_tick", "port": "tick"},
                "to": {"node": "output", "port": "run"},
            }
        )
        plan, diagnostics, _ = plan_for(model)
        self.assertIsNone(plan)
        self.assertEqual(reasons(diagnostics), ["required-input-missing"])
        self.assertEqual(diagnostics[0].code, "EFW0303")

    def test_branch_condition_missing(self) -> None:
        model = branch_model()
        model["links"] = [link for link in model["links"] if link["id"] != "l_flag_gate"]
        plan, diagnostics, _ = plan_for(model)
        self.assertIsNone(plan)
        self.assertIn("required-input-missing", reasons(diagnostics))
        self.assertEqual({item.code for item in diagnostics}, {"EFW0303"})

    def test_unowned_node_reports(self) -> None:
        model = fixture()
        model["components"] = [item for item in model["components"] if item["id"] != "sample_tick"]
        model["links"] = []
        plan, diagnostics, _ = plan_for(model)
        self.assertIsNone(plan)
        self.assertEqual(reasons(diagnostics), ["unowned-node", "unowned-node"])


if __name__ == "__main__":
    unittest.main()
