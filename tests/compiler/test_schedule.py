"""执行计划结构正反例：§23.4 ExecutionPlanView 的闭合边界与诊断映射。"""
from __future__ import annotations

import unittest

from jsonschema import Draft202012Validator

from efw_studio.compiler.schema import load_schema, validate_execution_plan


def validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema("schedule"))


def example() -> dict:
    return {
        "version": 1,
        "input_fingerprint": "a" * 64,
        "task_order": ["task/sensing/sample_tick"],
        "tasks": [
            {
                "id": "task/sensing/sample_tick",
                "module": "sensing",
                "config": {
                    "period_ms": 10,
                    "deadline_ms": 10,
                    "budget_us": 500,
                    "criticality": "normal",
                    "overrun_policy": "record",
                    "callback_failure_policy": "record",
                },
                "entry": {"node": "sample_tick", "port": "tick"},
                "previous_captures": [],
                "inboxes": [],
                "state_regions": [],
                "steps": [
                    {
                        "id": "step/sensor",
                        "node_id": "sensor",
                        "gate": {"kind": "event", "source": {"node": "sample_tick", "port": "tick"}},
                        "inputs": [],
                        "outputs": ["slot/sensor/value"],
                        "success_event": {"node": "sensor", "port": "done"},
                        "op": {"kind": "call", "binding_phase": "run"},
                    },
                    {
                        "id": "step/output",
                        "node_id": "output",
                        "gate": {"kind": "any_current", "slot_ids": ["slot/sensor/value"]},
                        "inputs": [{"port": "in", "slot_id": "slot/sensor/value", "read": "current"}],
                        "outputs": [],
                        "success_event": {"node": "output", "port": "done"},
                        "op": {"kind": "call", "binding_phase": "run"},
                    },
                ],
            }
        ],
        "initialization": {
            "module_order": ["sensing"],
            "modules": [{"module": "sensing", "binding_order": ["sensor", "output"], "task_init": None}],
        },
        "shutdown": ["sensing/output", "sensing/sensor"],
        "channels": [],
        "resources": {
            "known_payload_bytes": 4,
            "unknown_items": [],
            "task_count": 1,
            "slot_count": 1,
            "channel_count": 0,
            "context_count": 0,
        },
    }


class ExecutionPlanSchemaTest(unittest.TestCase):
    def assert_valid(self, value: dict) -> None:
        errors = sorted(validator().iter_errors(value), key=lambda item: list(item.path))
        self.assertEqual(errors, [], msg="\n".join(item.message for item in errors))

    def assert_invalid(self, value: dict) -> None:
        self.assertNotEqual(list(validator().iter_errors(value)), [])

    def test_sensor_demo_plan_is_valid(self) -> None:
        self.assert_valid(example())

    def test_previous_read_is_valid(self) -> None:
        value = example()
        value["tasks"][0]["previous_captures"] = ["slot/sensor/value"]
        value["tasks"][0]["steps"][1]["inputs"][0]["read"] = "previous"
        self.assert_valid(value)

    def test_unknown_root_field_rejected(self) -> None:
        value = example()
        value["schedule"] = []
        self.assert_invalid(value)

    def test_missing_resources_rejected(self) -> None:
        value = example()
        del value["resources"]
        self.assert_invalid(value)

    def test_step_id_must_follow_pattern(self) -> None:
        value = example()
        value["tasks"][0]["steps"][0]["id"] = "sensor"
        self.assert_invalid(value)

    def test_task_id_must_follow_pattern(self) -> None:
        value = example()
        value["tasks"][0]["id"] = "tick"
        self.assert_invalid(value)

    def test_slot_ids_are_required_in_outputs(self) -> None:
        value = example()
        value["tasks"][0]["steps"][0]["outputs"] = ["sensor/value"]
        self.assert_invalid(value)

    def test_call_op_rejects_extra_fields(self) -> None:
        value = example()
        value["tasks"][0]["steps"][0]["op"]["function"] = "read_sensor"
        self.assert_invalid(value)

    def test_branch_success_event_must_be_null(self) -> None:
        value = example()
        value["tasks"][0]["steps"][0]["op"] = {
            "kind": "branch",
            "condition_port": "condition",
            "on_true": {"node": "sensor", "port": "run"},
            "on_false": {"node": "output", "port": "run"},
        }
        self.assert_invalid(value)
        value["tasks"][0]["steps"][0]["success_event"] = None
        self.assert_valid(value)

    def test_task_order_is_unique(self) -> None:
        value = example()
        value["task_order"] = ["task/sensing/sample_tick", "task/sensing/sample_tick"]
        self.assert_invalid(value)

    def test_init_task_is_closed(self) -> None:
        value = example()
        value["initialization"]["modules"][0]["task_init"] = {
            "id": "init/sensing/sample_init",
            "entry": {"node": "sample_init", "port": "start"},
            "previous_captures": [],
            "steps": [],
            "period_ms": 10,
        }
        self.assert_invalid(value)
        del value["initialization"]["modules"][0]["task_init"]["period_ms"]
        self.assert_valid(value)

    def test_validate_execution_plan_reports_file_and_pointer(self) -> None:
        diagnostics = validate_execution_plan({"version": 1})
        self.assertTrue(diagnostics)
        self.assertEqual({item.code for item in diagnostics}, {"EFW0101"})
        self.assertEqual({item.location.file for item in diagnostics}, {"generated/schedule.json"})
        self.assertTrue(all(item.location.json_pointer for item in diagnostics))

    def test_validate_execution_plan_accepts_example(self) -> None:
        self.assertEqual(validate_execution_plan(example()), ())


if __name__ == "__main__":
    unittest.main()
