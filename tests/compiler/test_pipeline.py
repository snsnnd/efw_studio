"""编译流水线：check/compile 的正反例、确定性与零产物约束。"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from efw_studio.project_session import load_snapshot, runtime_source_hash
from efw_studio.compiler.api import CompileOptions, ProjectSnapshot, SourceFile
from efw_studio.compiler.canonical import sha256_hex
from efw_studio.compiler.codegen import _safe_relative
from efw_studio.compiler.pipeline import build_inputs_for, check_project, compile_project
from efw_studio.compiler.registry import load_registry
from efw_studio.source.snapshot import FieldFact, FunctionFact, RecordFact, build_index

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "schemas" / "fixtures" / "sensor_demo.efw.json"
REGISTRY, REGISTRY_DIAGNOSTICS = load_registry()
BUILD_HASH = "build-hash"
SOURCE_PATH = "src/sensing/sensor.c"


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def fact(
    name: str, params: tuple[str, ...] = (), return_type: str = "void", path: str = SOURCE_PATH
) -> FunctionFact:
    return FunctionFact(
        name=name,
        path=path,
        line=1,
        return_type=return_type,
        params=params,
        confidence="verified",
        definition=True,
    )


def snapshot(
    model: dict | None = None,
    facts: tuple[FunctionFact, ...] | None = None,
    records: tuple[RecordFact, ...] = (),
) -> ProjectSnapshot:
    content = "/* generated fixture */\n"
    source = SourceFile(path=SOURCE_PATH, sha256=sha256_hex(content.encode("utf-8")), content=content)
    chosen = facts if facts is not None else (fact("read_sensor", return_type="float"), fact("write_value", ("float",)))
    index = build_index((source,), chosen, BUILD_HASH, records)
    return ProjectSnapshot(
        model=model if model is not None else fixture(),
        model_revision="rev-1",
        sources=(source,),
        source_index=index,
        profile={"kind": "host", "profile": "host_default"},
        runtime_source_hash="runtime-hash",
        registry=REGISTRY,
    )


class CheckProjectTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertEqual(REGISTRY_DIAGNOSTICS, ())

    def test_check_returns_plan_and_fingerprint(self) -> None:
        result = check_project(snapshot())
        self.assertEqual(result.diagnostics, ())
        self.assertTrue(result.ok)
        self.assertEqual(result.plan["task_order"], ["task/sensing/sample_tick"])
        self.assertEqual(len(result.semantic_hash), 64)
        self.assertEqual(len(result.input_fingerprint), 64)
        self.assertNotEqual(result.request_hash, result.semantic_hash)

    def test_registry_hash_changes_fingerprint(self) -> None:
        baseline = check_project(snapshot())
        changed_registry = replace(REGISTRY, hash="f" * 64)
        changed = check_project(replace(snapshot(), registry=changed_registry))
        self.assertTrue(baseline.ok)
        self.assertTrue(changed.ok)
        self.assertNotEqual(baseline.input_fingerprint, changed.input_fingerprint)

    def test_runtime_source_hash_is_available(self) -> None:
        value = runtime_source_hash()
        self.assertEqual(len(value), 64)
        self.assertNotEqual(value, "0" * 64)

        result = check_project(snapshot(), CompileOptions(optimize_slots=True))
        self.assertFalse(result.ok)
        self.assertEqual({item.reason for item in result.diagnostics}, {"optimize-slots"})
        self.assertIsNone(result.plan)

    def test_schema_error_returns_early(self) -> None:
        model = fixture()
        model["tick_ms"] = 0
        result = check_project(snapshot(model))
        self.assertFalse(result.ok)
        self.assertIsNone(result.plan)
        self.assertEqual({item.code for item in result.diagnostics}, {"EFW0101"})

    def test_unverified_function_reports(self) -> None:
        result = check_project(snapshot(facts=(fact("write_value", ("float",)),)))
        self.assertFalse(result.ok)
        self.assertIn("function-not-found", {item.reason for item in result.diagnostics})
        self.assertIsNone(result.plan)


class CompileProjectTest(unittest.TestCase):
    def test_artifacts_are_complete_and_parseable(self) -> None:
        result = compile_project(snapshot())
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        names = [artifact.name for artifact in result.artifacts]
        self.assertEqual(
            names,
            [
                "generated/efw_generated.h",
                "generated/efw_app.c",
                "generated/efw_slots.h",
                "generated/efw_slots.c",
                "generated/blueprint.ir.json",
                "generated/schedule.json",
                "generated/efw_host_main.c",
                "generated/CMakeLists.txt",
            ],
        )
        content = {artifact.name: artifact.content for artifact in result.artifacts}
        self.assertIn("extern float read_sensor(void);", content["generated/efw_app.c"])
        self.assertIn("read_sensor()", content["generated/efw_app.c"])
        self.assertIn("write_value(in_in)", content["generated/efw_app.c"])
        self.assertIn("float efw_slot_sensor_value_get(void);", content["generated/efw_slots.h"])
        schedule = json.loads(content["generated/schedule.json"])
        self.assertEqual(schedule["task_order"], ["task/sensing/sample_tick"])
        ir = json.loads(content["generated/blueprint.ir.json"])
        self.assertEqual(ir["nodes"][0]["id"], "output")
        for artifact in result.artifacts:
            self.assertEqual(artifact.sha256, sha256_hex(artifact.content.encode("utf-8")))

    def test_artifacts_are_reproducible_under_array_reorder(self) -> None:
        baseline = compile_project(snapshot())
        model = fixture()
        model["components"].reverse()
        model["links"].reverse()
        model["slots"].reverse()
        reordered = compile_project(snapshot(model))
        self.assertTrue(reordered.ok)
        self.assertEqual(
            [(item.name, item.sha256) for item in reordered.artifacts],
            [(item.name, item.sha256) for item in baseline.artifacts],
        )

    def test_generated_lifecycle_enters_running_and_retries_shutdown(self) -> None:
        result = compile_project(snapshot())
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        header = content["generated/efw_generated.h"]
        app = content["generated/efw_app.c"]
        main = content["generated/efw_host_main.c"]
        self.assertIn("efw_status_t efw_generated_start(void);", header)
        start = app[app.index("efw_status_t efw_generated_start(void)"):app.index("efw_status_t efw_generated_shutdown(void)")]
        self.assertIn("efw_app_start(&efw_generated_app)", start)
        self.assertIn("efw_app_step(&efw_generated_app)", start)
        self.assertIn("if (current == EFW_OK) efw_task_registered_0 = 0u;", app)
        self.assertIn("efw_app_remove_task", app)
        self.assertLess(main.index("efw_generated_start"), main.index("efw_generated_step"))
        self.assertLess(main.index("EFW_LIFECYCLE_MAINTENANCE"), main.index("efw_generated_shutdown"))
        self.assertNotIn("EFW_LIFECYCLE_SAFE_STOP", main)
        self.assertNotIn("internal/scheduler.h", app)
        self.assertNotIn("efw_scheduler_", app)

    def test_generated_output_has_no_legacy_pump_or_manifest(self) -> None:
        result = compile_project(snapshot())
        self.assertTrue(result.ok)
        names = [artifact.name for artifact in result.artifacts]
        self.assertFalse(any("efw_runtime" in name or "manifest" in name for name in names))
        content = {artifact.name: artifact.content for artifact in result.artifacts}
        app = content["generated/efw_app.c"]
        self.assertNotIn("HAL_GetTick", app)
        self.assertNotIn("efw_component_tick", app)
        self.assertNotIn("efw_component_startup", app)
        self.assertNotIn("efw_scheduler_tick", app)

    def test_display_label_does_not_change_semantics_or_artifacts(self) -> None:
        labeled = fixture()
        sensor = next(item for item in labeled["components"] if item["id"] == "sensor")
        sensor["label"] = "温度传感器"
        base = compile_project(snapshot())
        changed = compile_project(snapshot(labeled))
        self.assertTrue(base.ok)
        self.assertTrue(changed.ok)
        self.assertEqual(base.input_fingerprint, changed.input_fingerprint)
        self.assertEqual(
            [(item.name, item.sha256) for item in base.artifacts],
            [(item.name, item.sha256) for item in changed.artifacts],
        )

    def test_user_main_omits_generated_entry(self) -> None:
        base = snapshot()
        inputs = build_inputs_for(base)
        self.assertIsNotNone(inputs)
        result = compile_project(replace(base, build_inputs=replace(inputs, has_user_main=True)))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        names = [artifact.name for artifact in result.artifacts]
        self.assertNotIn("generated/efw_host_main.c", names)
        self.assertIn("generated/CMakeLists.txt", names)
        cmake = next(item.content for item in result.artifacts if item.name == "generated/CMakeLists.txt")
        self.assertNotIn("efw_host_main.c", cmake)

    def test_generated_cmake_has_cross_platform_host_flags(self) -> None:
        result = compile_project(snapshot())
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        cmake = next(item.content for item in result.artifacts if item.name == "generated/CMakeLists.txt")
        self.assertIn("target_compile_options(sensor_demo PRIVATE /utf-8 /experimental:c11atomics)", cmake)
        self.assertIn("if(MSVC)", cmake)
        self.assertIn("target_link_libraries(sensor_demo PRIVATE m)", cmake)
        self.assertIn("else()", cmake)

        self.assertTrue(_safe_relative("src/a.c"))
        for bad in ("", "../outside", "C:/abs", "/abs", "src\\win", "src;x", 'src"x', "src$x", "src\nx"):
            self.assertFalse(_safe_relative(bad), bad)

    def test_build_path_injection_is_rejected_without_artifacts(self) -> None:
        for bad in ("../outside", "/absolute/include", "src\\win", 'src";message(FATAL_ERROR "x'):
            model = fixture()
            model["platform"]["include_roots"] = [bad]
            result = compile_project(snapshot(model))
            self.assertFalse(result.ok, bad)
            self.assertEqual(result.artifacts, ())
            self.assertTrue(
                {"EFW0101", "EFW0340"} & {item.code for item in result.diagnostics},
                msg=bad,
            )

    def test_build_define_injection_is_rejected_without_artifacts(self) -> None:
        model = fixture()
        model["build"] = {"backend": "host_cmake", "compiler_id": "host", "configuration": "Release",
                          "defines": {"OK": "1", "BAD": 'x"\nmessage(FATAL_ERROR "x'}}
        result = compile_project(snapshot(model))
        self.assertFalse(result.ok)
        self.assertEqual(result.artifacts, ())
        self.assertIn("invalid-build-define", {item.reason for item in result.diagnostics})

    def test_signature_mismatch_yields_no_artifacts(self) -> None:
        result = compile_project(snapshot(facts=(fact("read_sensor", return_type="float"), fact("write_value", ("int",)))))
        self.assertFalse(result.ok)
        self.assertEqual(result.artifacts, ())
        self.assertEqual({item.reason for item in result.diagnostics}, {"signature-type"})
        self.assertEqual({item.code for item in result.diagnostics}, {"EFW0301"})

    def test_failed_check_yields_no_artifacts(self) -> None:
        model = fixture()
        model["links"] = []
        result = compile_project(snapshot(model))
        self.assertFalse(result.ok)
        self.assertEqual(result.artifacts, ())


def branch_model() -> dict:
    def call(function: str, returns: dict | None = None) -> dict:
        return {"function": function, "args": [], "returns": returns or {"kind": "void"}}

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
                "bindings": {"run": call("read_flag", {"kind": "value", "port": "flag"})},
            },
            {"id": "gate", "type": "logic.if", "parent": "m"},
            {
                "id": "no",
                "type": "processor.custom",
                "parent": "m",
                "ports": {"inputs": [], "outputs": []},
                "bindings": {"run": call("record_false")},
            },
            {
                "id": "yes",
                "type": "processor.custom",
                "parent": "m",
                "ports": {"inputs": [], "outputs": []},
                "bindings": {"run": call("record_true")},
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


class BranchCodegenTest(unittest.TestCase):
    def compile(self):
        content = "/* branch fixture */\n"
        source = SourceFile(path="src/m/branch.c", sha256=sha256_hex(content.encode("utf-8")), content=content)
        facts = (
            fact("read_flag", return_type="bool", path="src/m/branch.c"),
            fact("record_false", path="src/m/branch.c"),
            fact("record_true", path="src/m/branch.c"),
        )
        index = build_index((source,), facts, BUILD_HASH)
        snapshot = ProjectSnapshot(
            model=branch_model(),
            model_revision="rev-1",
            sources=(source,),
            source_index=index,
            profile={"kind": "host", "profile": "host_default"},
            registry=REGISTRY,
        )
        return compile_project(snapshot)

    def test_branch_generates_exclusive_tokens(self) -> None:
        result = self.compile()
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        app = {item.name: item.content for item in result.artifacts}["generated/efw_app.c"]
        self.assertIn("if (tok_tick_tick && dirty_efw_slot_flag_flag)", app)
        self.assertIn("if (in_condition)", app)
        self.assertIn("tok_gate_true = 1;", app)
        self.assertIn("tok_gate_false = 1;", app)
        self.assertIn("int tok_gate_true = 0;", app)
        self.assertIn("int tok_gate_false = 0;", app)

    def test_condition_missing_yields_no_artifacts(self) -> None:
        model = branch_model()
        model["links"] = [link for link in model["links"] if link["id"] != "l_flag_gate"]
        content = "/* branch fixture */\n"
        source = SourceFile(path="src/m/branch.c", sha256=sha256_hex(content.encode("utf-8")), content=content)
        facts = (
            fact("read_flag", return_type="bool", path="src/m/branch.c"),
            fact("record_false", path="src/m/branch.c"),
            fact("record_true", path="src/m/branch.c"),
        )
        index = build_index((source,), facts, BUILD_HASH)
        result = compile_project(
            ProjectSnapshot(
                model=model,
                model_revision="rev-1",
                sources=(source,),
                source_index=index,
                profile={"kind": "host", "profile": "host_default"},
                registry=REGISTRY,
            )
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.artifacts, ())


class RecordCodegenTest(unittest.TestCase):
    def test_record_flow_uses_sizeof_and_copy_slots(self) -> None:
        from efw_studio.project_session import load_snapshot

        project = REPO / "schemas" / "fixtures" / "record_flow_project"
        result = compile_project(load_snapshot(project))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        app = content["generated/efw_app.c"]
        slots_h = content["generated/efw_slots.h"]
        slots_c = content["generated/efw_slots.c"]
        self.assertIn('#include "msg.h"', slots_h)
        self.assertIn("void efw_slot_producer_sample_set(const Sample *value);", slots_h)
        self.assertIn("void efw_slot_producer_sample_get(Sample *out);", slots_h)
        self.assertIn("efw_slot_producer_sample = *value;", slots_c)
        self.assertIn("*out = efw_slot_producer_sample;", slots_c)
        self.assertIn('_Static_assert(sizeof(Sample) <= 65535u, "record payload exceeds mailbox item size");', app)
        self.assertIn("static uint8_t efw_topic_bus_buffer[1u * (sizeof(Sample))];", app)
        self.assertIn("&in_payload, (uint16_t)(sizeof(in_payload)), 0u", app)
        self.assertIn("&value, (uint16_t)(sizeof(value)), NULL", app)
        self.assertIn("efw_slot_sub_payload_set(&value);", app)
        ir = json.loads(content["generated/blueprint.ir.json"])
        record = ir["records"][0]
        self.assertEqual((record["id"], record["c_type"], record["header"]), ("sample", "Sample", "msg.h"))
        schedule = json.loads(content["generated/schedule.json"])
        self.assertEqual(schedule["channels"][0]["payload_type"], "record:sample")
        self.assertEqual(schedule["channels"][0]["capacity"], 1)

    def test_record_hooks_generate_calls_and_prototypes(self) -> None:
        from efw_studio.project_session import load_snapshot

        project = REPO / "schemas" / "fixtures" / "record_hooks_project"
        result = compile_project(load_snapshot(project))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        app = {item.name: item.content for item in result.artifacts}["generated/efw_app.c"]
        self.assertIn("extern void Sample_FromContext(Sample*, const Ctx*);", app)
        self.assertIn("extern void Sample_ToContext(const Sample*, Ctx*);", app)
        self.assertIn("extern Ctx *Ctx_Global(void);", app)
        self.assertIn("Sample payload = {0};", app)
        self.assertIn("Sample_FromContext(&payload, Ctx_Global());", app)
        self.assertIn("Sample_ToContext(&value, Ctx_Global());", app)
        self.assertIn("#include \"ctx.h\"", app)


class ContextCodegenTest(unittest.TestCase):
    def test_context_is_per_instance_static(self) -> None:
        from efw_studio.project_session import load_snapshot

        project = REPO / "schemas" / "fixtures" / "context_demo_project"
        result = compile_project(load_snapshot(project))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        app = content["generated/efw_app.c"]
        self.assertIn('#include "counter.h"', app)
        self.assertIn("static CounterContext efw_context_a;", app)
        self.assertIn("static CounterContext efw_context_b;", app)
        self.assertIn("bump(&efw_context_a)", app)
        self.assertIn("bump(&efw_context_b)", app)
        ir = json.loads(content["generated/blueprint.ir.json"])
        self.assertEqual([entry["node_id"] for entry in ir["contexts"]], ["a", "b"])
        self.assertEqual({entry["c_type"] for entry in ir["contexts"]}, {"CounterContext"})
        schedule = json.loads(content["generated/schedule.json"])
        self.assertEqual(schedule["resources"]["context_count"], 2)

    def test_context_initial_generates_designated_values(self) -> None:
        model = fixture()
        sensor = next(item for item in model["components"] if item["id"] == "sensor")
        sensor["context"] = {"c_type": "SensorContext", "header": "sensor.h", "initial": {"scale": 1, "count": 3}}
        sensor["bindings"]["run"]["args"] = [{"param": 0, "source": {"kind": "context"}}]
        record = RecordFact(
            name="SensorContext",
            kind="struct",
            path=SOURCE_PATH,
            line=1,
            fields=(
                FieldFact(name="scale", type="float", value_type="f32"),
                FieldFact(name="count", type="unsigned char", value_type="u8"),
                FieldFact(name="enabled", type="bool", value_type="bool"),
            ),
            confidence="verified",
        )
        result = compile_project(
            snapshot(model, facts=(fact("read_sensor", ("SensorContext*",), "float"), fact("write_value", ("float",))), records=(record,))
        )
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        app = {item.name: item.content for item in result.artifacts}["generated/efw_app.c"]
        self.assertIn(
            "static SensorContext efw_context_sensor = { .scale = 1.0f, .count = 3u };",
            app,
        )


class TopicCodegenTest(unittest.TestCase):
    def test_latest_topic_uses_mailbox_and_reader(self) -> None:
        from efw_studio.project_session import load_snapshot

        project = REPO / "schemas" / "fixtures" / "topic_latest_project"
        result = compile_project(load_snapshot(project))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        app = content["generated/efw_app.c"]
        self.assertIn("static efw_mailbox_t efw_topic_latest_bus;", app)
        self.assertIn("efw_mailbox_init_owned(&efw_topic_latest_bus", app)
        self.assertIn("efw_mailbox_publish_owned(&efw_topic_latest_bus", app)
        self.assertIn("efw_mailbox_read_new_owned(&efw_topic_latest_bus, &efw_reader_sub", app)
        schedule = json.loads(content["generated/schedule.json"])
        self.assertEqual(schedule["tasks"][1]["inboxes"][0]["id"], "inbox/sub")

    def test_queue_topic_drops_newest_without_failing_task(self) -> None:
        from efw_studio.project_session import load_snapshot

        project = REPO / "schemas" / "fixtures" / "topic_queue_project"
        result = compile_project(load_snapshot(project))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        app = {item.name: item.content for item in result.artifacts}["generated/efw_app.c"]
        self.assertIn("static efw_spsc_channel_t efw_topic_q_bus;", app)
        self.assertIn("efw_spsc_channel_init_owned(&efw_topic_q_bus", app)
        self.assertIn("efw_spsc_channel_push_owned(&efw_topic_q_bus", app)
        self.assertIn("status != EFW_ERR_FULL", app)
        self.assertIn("efw_spsc_channel_pop_owned(&efw_topic_q_bus", app)


    def test_state_region_generates_priority_and_pending(self) -> None:
        from efw_studio.project_session import load_snapshot

        project = REPO / "schemas" / "fixtures" / "state_demo_project"
        result = compile_project(load_snapshot(project))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        header = content["generated/efw_generated.h"]
        app = content["generated/efw_app.c"]
        self.assertIn("#define EFW_GENERATED_FSM_MAIN_MACHINE 0u", header)
        self.assertIn("#define EFW_GENERATED_FSM_MAIN_EVENT_RESET 0u", header)
        self.assertIn("efw_generated_state_post(uint16_t machine_index, uint16_t event_index);", header)
        self.assertIn("static void efw_state_step_fsm_main(void)", app)
        self.assertIn("case EFW_STATE_FSM_MAIN_IDLE:", app)
        self.assertIn("pending &= ~(1u << 1u);", app)
        self.assertIn("efw_state_step_fsm_main();", app)


    def test_lifecycle_generates_init_task_init_and_reverse_stop(self) -> None:
        from efw_studio.project_session import load_snapshot

        project = REPO / "schemas" / "fixtures" / "lifecycle_demo_project"
        result = compile_project(load_snapshot(project))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        app = content["generated/efw_app.c"]
        configure = app[app.index("efw_generated_configure"):app.index("efw_generated_shutdown")]
        self.assertLess(configure.index("init_a();"), configure.index("efw_init_zzz_mod_z_boot(NULL)"))
        self.assertLess(configure.index("efw_init_zzz_mod_z_boot(NULL)"), configure.index("init_b();"))
        self.assertLess(configure.index("init_b();"), configure.index("efw_init_aaa_mod_a_boot(NULL)"))
        self.assertLess(configure.index("efw_init_aaa_mod_a_boot(NULL)"), configure.index("efw_app_add_task"))
        cleanup = app[app.index("efw_generated_cleanup"):app.index("efw_generated_configure")]
        self.assertLess(cleanup.index("stop_b();"), cleanup.index("stop_a();"))
        schedule = json.loads(content["generated/schedule.json"])
        self.assertEqual(schedule["initialization"]["module_order"], ["zzz_mod", "aaa_mod"])


class SourceReadDiagnosticsTest(unittest.TestCase):
    def test_unreadable_source_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(FIXTURE, root / "efw.json")
            (root / "src" / "sensing").mkdir(parents=True)
            (root / "src" / "sensing" / "bad.c").write_bytes(b"\xff")
            checked = check_project(load_snapshot(root))
            self.assertTrue(
                any(item.reason == "source-not-utf8" for item in checked.diagnostics),
                msg="\n".join(item.message for item in checked.diagnostics),
            )


if __name__ == "__main__":
    unittest.main()
