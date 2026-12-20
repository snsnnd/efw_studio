"""端口解析正反例：端口、槽位、所有权、话题与 §21 诊断码。"""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from efw_studio.compiler.api import CompileOptions, SourceFile
from efw_studio.compiler.registry import load_registry
from efw_studio.compiler.resolve import resolve_editor, resolve_model
from efw_studio.compiler.schema import validate_resolved_graph
from efw_studio.source.snapshot import FieldFact, FunctionFact, RecordFact, build_index

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "schemas" / "fixtures" / "sensor_demo.efw.json"
STATE_FIXTURE = REPO / "schemas" / "fixtures" / "state_demo_project" / "efw.json"
REGISTRY, REGISTRY_DIAGNOSTICS = load_registry()


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def node(model: dict, node_id: str) -> dict:
    for component in model["components"]:
        if component["id"] == node_id:
            return component
    raise AssertionError(f"缺少节点 {node_id}")


def remove(model: dict, node_id: str) -> None:
    model["components"] = [item for item in model["components"] if item["id"] != node_id]


def resolve(model: dict, options: CompileOptions | None = None, index=None):
    return resolve_model(model, REGISTRY, options, index)


def codes(model: dict, options: CompileOptions | None = None) -> list[str]:
    return [item.code for item in resolve(model, options).diagnostics]


def reasons(model: dict, options: CompileOptions | None = None) -> list[str]:
    return [item.reason for item in resolve(model, options).diagnostics]


class FixtureResolveTest(unittest.TestCase):
    def test_editor_ports_match_complete_resolver(self) -> None:
        paths = [FIXTURE, *sorted((REPO / "schemas" / "fixtures").glob("*/efw.json"))]
        for path in paths:
            with self.subTest(path=path.name, parent=path.parent.name):
                model = json.loads(path.read_text(encoding="utf-8"))
                before = copy.deepcopy(model)
                editor = resolve_editor(model, REGISTRY).graph
                complete = resolve(model).graph
                nodes = {item["id"]: item for item in complete.nodes}
                for item in editor.nodes:
                    canonical = nodes[item["id"]]
                    self.assertNotIn("binding_status", item)
                    self.assertNotIn("task_id", item)
                    for direction in ("inputs", "outputs"):
                        ports = [{key: value for key, value in port.items() if key != "slot_id"}
                                 for port in canonical[direction]]
                        self.assertEqual(item[direction], ports)
                self.assertEqual(model, before)

    def test_registry_is_clean(self) -> None:
        self.assertEqual(REGISTRY_DIAGNOSTICS, ())

    def test_sensor_demo_resolves_without_diagnostics(self) -> None:
        result = resolve(fixture())
        self.assertEqual([item.message for item in result.diagnostics], [])

    def test_ports_are_derived_from_registry(self) -> None:
        graph = resolve(fixture()).graph
        ports = {item["id"]: item for item in graph.nodes}
        self.assertEqual([port["name"] for port in ports["sensor"]["inputs"]], ["run"])
        self.assertEqual(
            [(port["name"], port["channel"], port["value_type"]) for port in ports["sensor"]["outputs"]],
            [("done", "event", "void"), ("value", "data", "f32")],
        )
        self.assertEqual([port["name"] for port in ports["output"]["inputs"]], ["run", "in"])
        self.assertEqual(ports["sensor"]["role"], "adapter")
        self.assertEqual(ports["sensor"]["binding_status"], "valid")

    def test_slots_are_read_only_static_and_shared(self) -> None:
        graph = resolve(fixture()).graph
        self.assertEqual(len(graph.slots), 1)
        slot = graph.slots[0]
        self.assertEqual(slot["id"], "slot/sensor/value")
        self.assertEqual(slot["owner"], {"node": "sensor", "port": "value"})
        self.assertEqual(slot["module"], "sensing")
        self.assertFalse(slot["writable"])
        self.assertEqual(slot["storage"], "static")
        self.assertTrue(slot["observable"])
        self.assertEqual(slot["consumers"], ["l_sensor_output"])

    def test_task_config_and_ownership(self) -> None:
        graph = resolve(fixture()).graph
        self.assertEqual(len(graph.tasks), 1)
        task = graph.tasks[0]
        self.assertEqual(task["id"], "task/sensing/sample_tick")
        self.assertEqual(task["config"]["period_ms"], 10)
        self.assertEqual(task["config"]["deadline_ms"], 10)
        self.assertEqual(task["config"]["budget_us"], 500)
        self.assertEqual(task["owned_nodes"], ["output", "sample_tick", "sensor"])
        nodes = {item["id"]: item for item in graph.nodes}
        self.assertEqual(nodes["output"]["task_id"], task["id"])

    def test_native_identity_survives_resolution(self) -> None:
        model = {
            "version": 2,
            "name": "native_identity",
            "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "components": [
                {"id": "module", "type": "module", "source_dir": "src"},
                {"id": "tick", "type": "task.tick", "parent": "module"},
                {"id": "gpio", "type": "hal.gpio_in", "parent": "module"},
            ],
            "links": [],
        }
        graph = resolve(model).graph
        gpio = next(item for item in graph.nodes if item["id"] == "gpio")
        self.assertEqual(gpio["execution_kind"], "runtime_native")
        self.assertEqual(gpio["native"], "stm32.hal.gpio_in")
        self.assertEqual(gpio["resource_binding"], {
            "capability": "efw.hal.gpio_input",
            "abi": "efw.hal.v1",
            "activation": "tick",
            "resource_kind": "gpio_input",
        })



class TopicResolveTest(unittest.TestCase):
    def model(self) -> dict:
        return {
            "version": 2,
            "name": "topic_demo",
            "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "components": [
                {"id": "mod_a", "type": "module", "source_dir": "src/a"},
                {"id": "tick_a", "type": "task.tick", "parent": "mod_a"},
                {
                    "id": "pub",
                    "type": "event.publisher",
                    "parent": "mod_a",
                    "props": {"topic_ref": "bus", "payload_type": "f32"},
                },
                {"id": "mod_b", "type": "module", "source_dir": "src/b"},
                {"id": "tick_b", "type": "task.tick", "parent": "mod_b"},
                {
                    "id": "sub",
                    "type": "event.subscriber",
                    "parent": "mod_b",
                    "props": {"topic_ref": "bus", "payload_type": "f32"},
                },
                {
                    "id": "bus",
                    "type": "event.topic",
                    "props": {"name": "bus", "mode": "latest", "payload_type": "f32"},
                },
            ],
            "links": [
                {
                    "id": "l_a",
                    "kind": "connection",
                    "channel": "event",
                    "from": {"node": "tick_a", "port": "tick"},
                    "to": {"node": "pub", "port": "run"},
                },
                {
                    "id": "l_b",
                    "kind": "connection",
                    "channel": "event",
                    "from": {"node": "tick_b", "port": "tick"},
                    "to": {"node": "sub", "port": "poll"},
                },
                {
                    "id": "l_pub",
                    "kind": "connection",
                    "channel": "event",
                    "from": {"node": "mod_a", "port": "publish_pub"},
                    "to": {"node": "bus", "port": "pub"},
                },
                {
                    "id": "l_pub_payload",
                    "kind": "connection",
                    "channel": "data",
                    "from": {"node": "mod_a", "port": "publish_pub_payload"},
                    "to": {"node": "bus", "port": "payload"},
                },
                {
                    "id": "l_sub",
                    "kind": "connection",
                    "channel": "event",
                    "from": {"node": "bus", "port": "sub"},
                    "to": {"node": "mod_b", "port": "subscribe_sub"},
                },
                {
                    "id": "l_sub_payload",
                    "kind": "connection",
                    "channel": "data",
                    "from": {"node": "bus", "port": "payload"},
                    "to": {"node": "mod_b", "port": "subscribe_sub_payload"},
                },
            ],
        }

    def test_module_ports_are_projected(self) -> None:
        result = resolve(self.model())
        self.assertEqual([item.message for item in result.diagnostics], [])
        nodes = {item["id"]: item for item in result.graph.nodes}
        self.assertEqual(
            [port["name"] for port in nodes["mod_a"]["outputs"]],
            ["publish_pub", "publish_pub_payload"],
        )
        self.assertEqual(
            [port["name"] for port in nodes["mod_b"]["inputs"]],
            ["subscribe_sub", "subscribe_sub_payload"],
        )
        self.assertEqual(len(result.graph.topics), 1)
        topic = result.graph.topics[0]
        self.assertEqual(topic["publisher"], "mod_a")
        self.assertEqual(topic["subscribers"], ["mod_b"])
        self.assertEqual(topic["mode"], "latest")
        self.assertEqual(topic["capacity"], 1)
        self.assertEqual(validate_resolved_graph(result.graph.as_dict()), ())

    def test_module_to_module_direct_link_rejected(self) -> None:
        model = self.model()
        model["links"].append(
            {
                "id": "l_direct",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "mod_a", "port": "publish_pub"},
                "to": {"node": "mod_b", "port": "subscribe_sub"},
            }
        )
        self.assertIn("EFW0310", codes(model))

    def test_topic_without_publisher_rejected(self) -> None:
        model = self.model()
        remove(model, "pub")
        model["links"] = [link for link in model["links"] if link["id"] not in ("l_a", "l_pub", "l_pub_payload")]
        self.assertIn("EFW0311", codes(model))

    def test_payload_type_mismatch_rejected(self) -> None:
        model = self.model()
        node(model, "sub")["props"]["payload_type"] = "i32"
        self.assertIn("EFW0311", codes(model))

    def test_latest_rejects_queue_props(self) -> None:
        model = self.model()
        node(model, "bus")["props"]["queue_depth"] = 2
        self.assertIn("latest-mode-props", reasons(model))

    def test_duplicate_topic_name_rejected(self) -> None:
        model = self.model()
        model["components"].append(
            {"id": "bus2", "type": "event.topic", "props": {"name": "bus", "mode": "latest"}}
        )
        self.assertIn("duplicate-topic-name", reasons(model))

    def test_queue_requires_single_subscriber(self) -> None:
        model = self.model()
        node(model, "bus")["props"]["mode"] = "queue"
        model["components"] = [item for item in model["components"] if item["id"] != "sub"]
        model["links"] = [
            link for link in model["links"]
            if link["id"] not in ("l_b", "l_sub", "l_sub_payload")
        ]
        self.assertIn("queue-subscriber-count", reasons(model))

    def test_route_must_match_topic_ref(self) -> None:
        model = self.model()
        model["links"] = [link for link in model["links"] if link["id"] != "l_pub_payload"]
        self.assertIn("topic-route-mismatch", reasons(model))

    def test_subscriber_poll_must_follow_tick(self) -> None:
        model = self.model()
        for link in model["links"]:
            if link["id"] == "l_b":
                link["from"] = {"node": "tick_a", "port": "tick"}
        self.assertIn("subscriber-poll-not-tick", reasons(model))


class StateResolveTest(unittest.TestCase):
    def model(self) -> dict:
        return json.loads(STATE_FIXTURE.read_text(encoding="utf-8"))

    def test_state_machine_allows_loop_and_fan_in(self) -> None:
        result = resolve(self.model())
        self.assertEqual([item.message for item in result.diagnostics], [])
        self.assertEqual(validate_resolved_graph(result.graph.as_dict()), ())

    def test_initial_count_enforced(self) -> None:
        model = self.model()
        node(model, "running")["props"]["initial"] = True
        self.assertIn("initial-count", reasons(model))

    def test_branch_requires_event(self) -> None:
        model = self.model()
        node(model, "run_br")["props"]["true_event"] = ""
        node(model, "run_br")["props"]["false_event"] = ""
        self.assertIn("branch-without-event", reasons(model))

    def test_priority_only_on_terminal_edge(self) -> None:
        model = self.model()
        for link in model["links"]:
            if link["id"] == "l_idle_start":
                link["priority"] = 1
        self.assertIn("priority-not-terminal", reasons(model))

    def test_machine_requires_tick(self) -> None:
        model = self.model()
        remove(model, "fsm_tick")
        self.assertIn("machine-without-tick", reasons(model))


class LifecycleResolveTest(unittest.TestCase):
    def model(self, init_binding: dict | None = None) -> dict:
        components = [
            {"id": "m", "type": "module", "source_dir": "src/m"},
            {"id": "tick", "type": "task.tick", "parent": "m"},
            {
                "id": "sensor",
                "type": "sensor.custom",
                "parent": "m",
                "ports": {
                    "inputs": [{"name": "in", "value_type": "f32"}],
                    "outputs": [{"name": "value", "value_type": "f32"}],
                },
                "bindings": {
                    "run": {
                        "function": "read_x",
                        "args": [],
                        "returns": {"kind": "value", "port": "value"},
                    }
                },
            },
        ]
        if init_binding is not None:
            components[-1]["bindings"]["init"] = init_binding
        return {
            "version": 2,
            "name": "lifecycle",
            "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "components": components,
            "links": [],
        }

    def test_init_after_unknown_and_self(self) -> None:
        model = self.model()
        node(model, "m")["init_after"] = ["missing"]
        self.assertIn("init-after-unknown", reasons(model))

        model = self.model()
        node(model, "m")["init_after"] = ["m"]
        self.assertIn("init-after-self", reasons(model))

    def test_init_after_cycle_reports_efw0322(self) -> None:
        model = self.model()
        model["components"].append({"id": "m2", "type": "module", "source_dir": "src/m2"})
        node(model, "m")["init_after"] = ["m2"]
        node(model, "m2")["init_after"] = ["m"]
        self.assertIn("init-after-cycle", reasons(model))

    def test_lifecycle_binding_cannot_read_runtime_data(self) -> None:
        model = self.model(
            {"function": "init_x", "args": [{"param": 0, "source": {"kind": "port", "name": "in"}}], "returns": {"kind": "void"}}
        )
        self.assertIn("lifecycle-data-arg", reasons(model))

    def test_lifecycle_binding_cannot_return_value(self) -> None:
        model = self.model(
            {"function": "init_x", "args": [], "returns": {"kind": "value", "port": "value"}}
        )
        self.assertIn("lifecycle-value-return", reasons(model))


class RecordHookResolveTest(unittest.TestCase):
    def model(self) -> dict:
        return {
            "version": 2,
            "name": "record_hooks",
            "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "types": [{"id": "sample", "c_type": "Sample", "header": "msg.h"}],
            "components": [
                {"id": "m", "type": "module", "source_dir": "src"},
                {"id": "tick", "type": "task.tick", "parent": "m"},
                {"id": "pub", "type": "event.publisher", "parent": "m", "props": {"topic_ref": "bus"}},
                {"id": "sub", "type": "event.subscriber", "parent": "m", "props": {"topic_ref": "bus"}},
                {
                    "id": "bus",
                    "type": "event.topic",
                    "props": {"name": "bus", "mode": "latest", "payload_type": "record:sample"},
                    "hooks": {
                        "publish": "Sample_FromContext",
                        "subscribe": "Sample_ToContext",
                        "context": {"c_type": "Ctx", "header": "ctx.h", "accessor": "Ctx_Global"},
                    },
                },
            ],
            "links": [
                {"id": "l_tick_pub", "kind": "connection", "channel": "event",
                 "from": {"node": "tick", "port": "tick"}, "to": {"node": "pub", "port": "run"}},
                {"id": "l_tick_sub", "kind": "connection", "channel": "event",
                 "from": {"node": "tick", "port": "tick"}, "to": {"node": "sub", "port": "poll"}},
                {"id": "l_route_pub", "kind": "connection", "channel": "event",
                 "from": {"node": "m", "port": "publish_pub"}, "to": {"node": "bus", "port": "pub"}},
                {"id": "l_route_sub", "kind": "connection", "channel": "event",
                 "from": {"node": "bus", "port": "sub"}, "to": {"node": "m", "port": "subscribe_sub"}},
                {"id": "l_route_sub_payload", "kind": "connection", "channel": "data",
                 "from": {"node": "bus", "port": "payload"}, "to": {"node": "m", "port": "subscribe_sub_payload"}},
            ],
        }

    def index(self, facts: list[FunctionFact]):
        content = "/* hooks */\n"
        source = SourceFile(path="src/records.c", sha256="a" * 64, content=content)
        return build_index((source,), facts, "build-hash")

    def fact(self, name: str, params: tuple[str, ...], return_type: str = "void") -> FunctionFact:
        return FunctionFact(
            name=name, path="src/records.c", line=1, return_type=return_type,
            params=params, confidence="verified", definition=True,
        )

    def resolve(self, model: dict | None = None, facts=None):
        chosen = facts if facts is not None else (
            self.fact("Sample_FromContext", ("Sample *", "const Ctx *")),
            self.fact("Sample_ToContext", ("const Sample *", "Ctx *")),
            self.fact("Ctx_Global", (), "Ctx *"),
        )
        return resolve_model(model or self.model(), REGISTRY, source_index=self.index(list(chosen)))

    def test_hooks_resolve_and_validate(self) -> None:
        result = self.resolve()
        self.assertEqual([item.message for item in result.diagnostics], [])
        topic = result.graph.topics[0]
        self.assertEqual(topic["hooks"]["publish"]["function"], "Sample_FromContext")
        self.assertEqual(topic["hooks"]["subscribe"]["function"], "Sample_ToContext")
        self.assertEqual(topic["hooks"]["context"]["accessor"], "Ctx_Global")
        self.assertEqual(validate_resolved_graph(result.graph.as_dict()), ())

    def test_hooks_require_record(self) -> None:
        model = self.model()
        node(model, "bus")["props"]["payload_type"] = "void"
        result = self.resolve(model=model)
        self.assertIn("hook-requires-record", {item.reason for item in result.diagnostics})

    def test_unknown_record_type(self) -> None:
        model = self.model()
        model["types"] = []
        result = self.resolve(model=model)
        self.assertIn("topic-record-unknown", {item.reason for item in result.diagnostics})

    def test_hook_signature_and_accessor(self) -> None:
        result = self.resolve(facts=(
            self.fact("Sample_FromContext", ("Sample *",)),
            self.fact("Sample_ToContext", ("const Sample *", "Ctx *")),
            self.fact("Ctx_Global", ("int",), "Ctx *"),
        ))
        found = {item.reason for item in result.diagnostics}
        self.assertIn("hook-signature", found)
        self.assertIn("context-accessor-signature", found)

    def test_unverified_hook_is_rejected(self) -> None:
        result = self.resolve(facts=(self.fact("Ctx_Global", (), "Ctx *"),))
        self.assertIn("hook-function-not-found", {item.reason for item in result.diagnostics})


class ContextResolveTest(unittest.TestCase):
    def model(self) -> dict:
        model = fixture()
        sensor = node(model, "sensor")
        sensor["context"] = {"c_type": "SensorContext", "header": "sensor.h"}
        sensor["bindings"]["run"]["args"] = [{"param": 0, "source": {"kind": "context"}}]
        return model

    def test_context_declaration_resolves(self) -> None:
        result = resolve(self.model())
        self.assertEqual([item.message for item in result.diagnostics], [])
        self.assertEqual(result.graph.contexts[0]["node_id"], "sensor")
        self.assertEqual(result.graph.contexts[0]["c_type"], "SensorContext")
        self.assertEqual(result.graph.contexts[0]["header"], "sensor.h")
        self.assertEqual(result.graph.contexts[0]["initial"], {})

    def test_context_not_allowed_on_non_adapter(self) -> None:
        model = fixture()
        node(model, "sample_tick")["context"] = {"c_type": "Ctx", "header": "ctx.h"}
        self.assertIn("context-not-allowed", reasons(model))

    def test_context_arg_requires_declaration(self) -> None:
        model = fixture()
        node(model, "sensor")["bindings"]["run"]["args"] = [
            {"param": 0, "source": {"kind": "context"}}
        ]
        self.assertIn("context-missing", reasons(model))

    def test_context_arg_cannot_repeat(self) -> None:
        model = self.model()
        source = {"kind": "context"}
        node(model, "sensor")["bindings"]["run"]["args"] = [
            {"param": 0, "source": source},
            {"param": 1, "source": source},
        ]
        self.assertIn("context-duplicate", reasons(model))

    def test_context_initial_needs_field_facts(self) -> None:
        model = self.model()
        node(model, "sensor")["context"]["initial"] = {"scale": 1.0}
        self.assertIn("context-initial-unverified", reasons(model))

    def record(self, *fields: FieldFact) -> RecordFact:
        return RecordFact(
            name="SensorContext",
            kind="struct",
            path="src/sensor.h",
            line=1,
            fields=fields,
            confidence="verified",
        )

    def index(self, *records: RecordFact):
        source = SourceFile(path="src/sensor.h", sha256="0" * 64, content="")
        facts = (
            FunctionFact(
                name="read_sensor",
                path="src/sensor.h",
                line=1,
                return_type="float",
                params=(),
                confidence="verified",
                definition=True,
            ),
            FunctionFact(
                name="write_value",
                path="src/sensor.h",
                line=2,
                return_type="void",
                params=("float",),
                confidence="verified",
                definition=True,
            ),
        )
        return build_index((source,), facts, "hash", records)

    def test_context_initial_resolves_with_record_fields(self) -> None:
        model = self.model()
        node(model, "sensor")["context"]["initial"] = {"scale": 1}
        record = self.record(
            FieldFact(name="scale", type="float", value_type="f32"),
            FieldFact(name="count", type="unsigned char", value_type="u8"),
        )
        result = resolve(model, index=self.index(record))
        self.assertEqual([item.message for item in result.diagnostics], [])
        context = result.graph.contexts[0]
        self.assertEqual(context["initial"], {"scale": 1})
        self.assertEqual([field["name"] for field in context["fields"]], ["scale", "count"])

    def test_context_initial_rejects_unknown_field(self) -> None:
        model = self.model()
        node(model, "sensor")["context"]["initial"] = {"gain": 1}
        result = resolve(
            model,
            index=self.index(self.record(FieldFact(name="scale", type="float", value_type="f32"))),
        )
        self.assertIn("context-initial-field", [item.reason for item in result.diagnostics])

    def test_context_initial_rejects_wrong_type_and_range(self) -> None:
        model = self.model()
        node(model, "sensor")["context"]["initial"] = {"scale": True, "count": 300}
        result = resolve(
            model,
            index=self.index(
                self.record(
                    FieldFact(name="scale", type="float", value_type="f32"),
                    FieldFact(name="count", type="unsigned char", value_type="u8"),
                )
            ),
        )
        self.assertEqual(
            [item.reason for item in result.diagnostics],
            ["context-initial-type", "context-initial-type"],
        )

    def test_context_initial_rejects_nested_record(self) -> None:
        model = self.model()
        node(model, "sensor")["context"]["initial"] = {"inner": 1}
        result = resolve(
            model,
            index=self.index(self.record(FieldFact(name="inner", type="Inner", value_type="struct:Inner"))),
        )
        self.assertEqual([item.reason for item in result.diagnostics], ["context-initial-unsupported"])


class ResolveNegativeTest(unittest.TestCase):
    def test_declaration_only_cannot_bind(self) -> None:
        model = fixture()
        source = SourceFile(path="src/sensing/sensor.c", sha256="0" * 64, content="")
        facts = (
            FunctionFact(
                name="read_sensor",
                path="src/sensing/sensor.c",
                line=1,
                return_type="float",
                params=(),
                confidence="verified",
                definition=False,
            ),
            FunctionFact(
                name="write_value",
                path="src/sensing/sensor.c",
                line=2,
                return_type="void",
                params=("float",),
                confidence="verified",
                definition=True,
            ),
        )
        result = resolve_model(model, REGISTRY, source_index=build_index((source,), facts, "hash"))
        self.assertIn("function-not-found", {item.reason for item in result.diagnostics})

    def test_missing_run_binding_reports_efw0210(self) -> None:
        model = fixture()
        node(model, "sensor").pop("bindings")
        result = resolve(model)
        self.assertIn("EFW0210", [item.code for item in result.diagnostics])
        sensor = next(item for item in result.graph.nodes if item["id"] == "sensor")
        self.assertEqual(sensor["binding_status"], "missing")

    def test_binding_value_port_must_be_data_output(self) -> None:
        model = fixture()
        node(model, "sensor")["bindings"]["run"]["returns"] = {"kind": "value", "port": "done"}
        self.assertIn("EFW0211", codes(model))

    def test_channel_cannot_be_mixed(self) -> None:
        model = fixture()
        model["links"][1]["channel"] = "event"
        self.assertIn("EFW0300", codes(model))

    def test_type_mismatch_rejected(self) -> None:
        model = fixture()
        node(model, "output")["ports"] = {
            "inputs": [{"name": "in", "value_type": "i32"}],
            "outputs": [],
        }
        self.assertIn("EFW0301", codes(model))

    def test_data_fan_in_rejected(self) -> None:
        model = fixture()
        model["components"].append(
            {
                "id": "sensor2",
                "type": "sensor.custom",
                "parent": "sensing",
                "bindings": {
                    "run": {"function": "read_other", "args": [], "returns": {"kind": "value", "port": "value"}}
                },
            }
        )
        model["links"].append(
            {
                "id": "l_second",
                "kind": "connection",
                "channel": "data",
                "from": {"node": "sensor2", "port": "value"},
                "to": {"node": "output", "port": "in"},
            }
        )
        self.assertIn("EFW0302", codes(model))

    def test_cross_module_link_rejected(self) -> None:
        model = fixture()
        model["components"].append({"id": "other", "type": "module"})
        model["components"].append(
            {
                "id": "sink",
                "type": "actuator.custom",
                "parent": "other",
                "bindings": {
                    "run": {
                        "function": "sink_run",
                        "args": [{"param": 0, "source": {"kind": "port", "name": "in"}}],
                        "returns": {"kind": "void"},
                    }
                },
            }
        )
        model["links"].append(
            {
                "id": "l_cross",
                "kind": "connection",
                "channel": "data",
                "from": {"node": "sensor", "port": "value"},
                "to": {"node": "sink", "port": "in"},
            }
        )
        self.assertIn("EFW0310", codes(model))

    def test_multiple_tick_roots_rejected(self) -> None:
        model = fixture()
        model["components"].append({"id": "sample_tick2", "type": "task.tick", "parent": "sensing"})
        found = reasons(model)
        self.assertIn("EFW0322", codes(model))
        self.assertIn("multiple-tick", found)

    def test_multiple_task_owners_rejected(self) -> None:
        model = fixture()
        model["components"].append({"id": "boot", "type": "task.init", "parent": "sensing"})
        model["links"].append(
            {
                "id": "l_boot",
                "kind": "connection",
                "channel": "event",
                "from": {"node": "boot", "port": "init"},
                "to": {"node": "output", "port": "run"},
            }
        )
        self.assertIn("EFW0322", codes(model))
        self.assertIn("multi-task-owner", reasons(model))

    def test_optimize_slots_rejected(self) -> None:
        self.assertIn("EFW0340", codes(fixture(), CompileOptions(optimize_slots=True)))

    def test_unknown_component_rejected(self) -> None:
        model = fixture()
        node(model, "sensor")["type"] = "sensor.does_not_exist"
        self.assertIn("EFW0200", codes(model))

    def test_unknown_endpoint_rejected(self) -> None:
        model = fixture()
        model["links"][0]["to"]["port"] = "nope"
        self.assertIn("EFW0300", codes(model))

    def test_node_outside_module_rejected(self) -> None:
        model = fixture()
        node(model, "output").pop("parent")
        self.assertIn("EFW0310", codes(model))

    def test_transition_across_modules_rejected(self) -> None:
        model = fixture()
        model["components"].append(
            {"id": "state_a", "type": "state.state", "parent": "sensing", "props": {"machine": "m"}}
        )
        model["components"].append({"id": "other", "type": "module"})
        model["components"].append(
            {"id": "state_b", "type": "state.state", "parent": "other", "props": {"machine": "m"}}
        )
        model["links"].append(
            {
                "id": "t_cross",
                "kind": "transition",
                "channel": "event",
                "from": {"node": "state_a", "port": "active"},
                "to": {"node": "state_b", "port": "enter"},
                "priority": 0,
            }
        )
        self.assertIn("EFW0321", codes(model))

    def test_slot_initial_type_must_match(self) -> None:
        model = fixture()
        model["slots"][0]["initial"] = True
        self.assertIn("EFW0301", reasons(model) + codes(model))

    def test_duplicate_component_id_rejected(self) -> None:
        model = fixture()
        duplicate = copy.deepcopy(node(model, "sensor"))
        model["components"].append(duplicate)
        self.assertIn("EFW0103", codes(model))


if __name__ == "__main__":
    unittest.main()
