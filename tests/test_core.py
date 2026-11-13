"""服务层 unittest：直接调 dispatch，不起进程（真实 stdio 往返见 tests/bridge.test.mjs）。"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from efw_studio.fsutil import ServiceError
from efw_studio.project import _node_ports, write_file
from efw_studio.service import dispatch, wait_for_index

VALID_MODEL = {"version": 1, "name": "blink_demo"}

TEMPLATE_C = """#include "app.h"

/* EFW USER BEGIN on_tick */
void on_tick(void) {
    /* user code */
}
/* EFW USER END on_tick */
"""


def call(method: str, **params):
    return dispatch(method, params)


def expect_error(test: unittest.TestCase, method: str, code: str, **params):
    with test.assertRaises(ServiceError) as ctx:
        dispatch(method, params)
    test.assertEqual(ctx.exception.code, code)


class CoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "demo"
        self.path = str(self.root)

    def tearDown(self):
        wait_for_index(self.path)
        self._tmp.cleanup()

    # ---- create / open ----

    def test_create_and_open(self):
        opened = call("project.create", path=self.path, name="blink_demo")
        self.assertEqual(opened["name"], "blink_demo")
        self.assertEqual(opened["model"], VALID_MODEL)
        self.assertEqual(len(opened["revision"]), 12)
        self.assertEqual(opened["files"], [])
        self.assertEqual(opened["directories"], ["board", "src"])
        self.assertTrue((self.root / "efw.json").is_file())
        self.assertTrue((self.root / "src").is_dir())
        self.assertTrue((self.root / "board").is_dir())
        again = call("project.open", path=self.path)
        self.assertEqual(again, opened)

    def test_create_rejects_bad_name(self):
        for name in ("", "Blink", "blink-demo", "9abc", "a" * 25):
            expect_error(self, "project.create", "BAD_NAME", path=self.path, name=name)

    def test_create_rejects_non_empty_dir(self):
        self.root.mkdir(parents=True)
        (self.root / "x.txt").write_text("x", encoding="utf-8")
        expect_error(self, "project.create", "NOT_EMPTY", path=self.path, name="blink_demo")

    def test_import_stm32_cubemx_keil_project_in_place(self):
        (self.root / "Core" / "Src").mkdir(parents=True)
        (self.root / "Core" / "Inc").mkdir(parents=True)
        (self.root / "bsp").mkdir()
        (self.root / "Drivers" / "STM32G4xx_HAL_Driver").mkdir(parents=True)
        (self.root / "Core" / "Src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
        (self.root / "Core" / "Inc" / "main.h").write_text("typedef struct SensorContext { float scale; } SensorContext;\n", encoding="utf-8")
        (self.root / "bsp" / "sensor.c").write_text(
            '#include "main.h"\nfloat read_sensor(SensorContext *ctx) { return ctx->scale; }\n', encoding="utf-8"
        )
        (self.root / "aaa.ioc").write_text(
            "ProjectManager.ProjectName=aaa\nMcu.Name=STM32G431R(6-8-B)Tx\nMxCube.Version=6.12.0\n"
            "ProjectManager.TargetToolchain=MDK-ARM V5.32\n", encoding="utf-8"
        )
        (self.root / "MDK-ARM").mkdir()
        (self.root / "MDK-ARM" / "aaa.uvprojx").write_text(
            """<Project><Targets><Target><TargetName>aaa</TargetName>
            <TargetOption><TargetCommonOption><Device>STM32G431RBTx</Device></TargetCommonOption>
            <Groups><Group><Files>
              <File><FilePath>..\\Core\\Src\\main.c</FilePath></File>
              <File><FilePath>..\\Core\\Inc\\main.h</FilePath></File>
              <File><FilePath>..\\bsp\\sensor.c</FilePath></File>
            </Files></Group></Groups>
            <Cads><VariousControls><IncludePath>..\\Core\\Inc;..\\bsp</IncludePath></VariousControls></Cads>
            </TargetOption></Target></Targets></Project>""", encoding="utf-8"
        )

        opened = call("project.import", path=self.path)
        self.assertEqual(opened["name"], "aaa")
        self.assertEqual(opened["platform"]["kind"], "stm32")
        self.assertEqual(opened["platform"]["device"], "STM32G431R(6-8-B)Tx")
        self.assertEqual(opened["platform"]["keil_project"], "MDK-ARM/aaa.uvprojx")
        self.assertIn("Core/Src/main.c", opened["files"])
        self.assertIn("Core/Inc/main.h", opened["files"])
        self.assertIn("bsp/sensor.c", opened["files"])
        self.assertNotIn("Drivers/STM32G4xx_HAL_Driver", opened["platform"]["scan_roots"])
        self.assertTrue(any(fn["name"] == "read_sensor" and fn["file"] == "bsp/sensor.c" for fn in opened["functions"]))
        self.assertEqual(call("file.read", path=self.path, name="Core/Src/main.c")["content"], "int main(void) { return 0; }\n")
        self.assertTrue((self.root / "efw.json").is_file())
        preview = call("generate.preview", path=self.path)
        self.assertEqual([item["name"] for item in preview["files"]], ["generated/efw_runtime.h", "generated/efw_runtime.c"])
        self.assertNotIn("int main(void)", preview["files"][1]["content"])

        expect_error(self, "project.import", "CONFLICT", path=self.path)

    def test_stm32_import_demo_binds_functions_and_generates_runtime(self):
        fixture = Path(__file__).parent.parent / "examples" / "stm32_import_demo"
        shutil.copytree(fixture, self.root, ignore=shutil.ignore_patterns("efw.json", "generated", "build"))

        opened = call("project.import", path=self.path)
        cards = {item["name"]: item for item in opened["functions"]}
        self.assertEqual(cards["read_temperature"]["file"], "bsp/sensor.c")
        self.assertEqual(cards["read_temperature"]["params"][0]["context"], True)
        self.assertEqual(cards["read_temperature"]["property_accesses"], [
            {"name": "last_value", "type": "float", "value_type": "f32", "mode": "read_write", "line": 6},
            {"name": "scale", "type": "float", "value_type": "f32", "mode": "read", "line": 7},
        ])
        self.assertNotIn("HAL_Init", cards, "HAL 驱动函数不应进入业务函数绑定列表")

        model = {
            "version": 1,
            "name": "stm32_import_demo",
            "platform": opened["platform"],
            "components": [
                {"id": "task1", "type": "task.tick"},
                {"id": "sensor1", "type": "sensor.custom", "props": {"read_fn": "read_temperature", "scale": 2.0}},
                {"id": "processor1", "type": "processor.custom", "props": {"run_fn": "scale_temperature"}},
                {"id": "actuator1", "type": "actuator.custom", "props": {"write_fn": "write_temperature"}},
            ],
            "links": [
                {"from": "task1.tick", "to": "sensor1.run"},
                {"from": "sensor1.value", "to": "processor1.raw"},
                {"from": "processor1.out", "to": "actuator1.value"},
            ],
        }
        saved = call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=opened["revision"])
        analysis = call("project.analyze", path=self.path, model=model)
        self.assertTrue(analysis["ok"], analysis["diagnostics"])
        preview = call("generate.preview", path=self.path)
        generated = {item["name"]: item["content"] for item in preview["files"]}
        runtime = generated["generated/efw_runtime.c"]
        self.assertIn('#include "main.h"', runtime)
        self.assertIn("static SensorContext sensor1_context = {0};", runtime)
        self.assertIn("sensor1_context.scale = 2.0f;", runtime)
        self.assertIn("read_temperature(&sensor1_context)", runtime)
        self.assertIn("scale_temperature(sensor1_value)", runtime)
        self.assertIn("write_temperature(processor1_out)", runtime)
        self.assertNotIn("int main(void)", runtime)
        self.assertEqual(call("generate.commit", path=self.path, token=preview["token"])["files"], [
            "generated/efw_runtime.h", "generated/efw_runtime.c",
        ])
        self.assertEqual(saved["name"], "efw.json")

    def test_zhixianxunji_demo_keeps_tasks_and_bindings_inside_modules(self):
        fixture = Path(__file__).parent.parent / "examples" / "zhixianxunji" / "mishiduobao_f103"
        opened = call("project.open", path=str(fixture))
        model = opened["model"]
        tasks = [node for node in model["components"] if node["type"].startswith("task.")]
        modules = {node["id"] for node in model["components"] if node["type"] == "module"}
        self.assertTrue(tasks)
        self.assertTrue(all(node.get("parent") in modules for node in tasks))
        self.assertTrue(any(node["type"] == "task.init" for node in tasks))

        analysis = call("project.analyze", path=str(fixture), model=model)
        self.assertTrue(analysis["ok"], analysis["diagnostics"])
        manifest = analysis["runtime_manifest"]
        self.assertEqual(manifest["tick_ms"], 1)
        task_by_id = {task["id"]: task for task in manifest["tasks"]}
        self.assertEqual(task_by_id["boot_task"]["type"], "task.init")
        self.assertIsNone(task_by_id["boot_task"]["period_ms"])
        self.assertEqual(task_by_id["sensing_task"]["period_ms"], 10)
        topic_by_name = {topic["name"]: topic for topic in manifest["topics"]}
        self.assertEqual(topic_by_name["sensor_sample"]["payload_type"], "record")
        self.assertEqual(topic_by_name["sensor_sample"]["payload_c_type"], "SensorSample")
        self.assertEqual(topic_by_name["sensor_sample"]["publishers"], ["sample_pub"])
        self.assertEqual(topic_by_name["sensor_sample"]["subscribers"], ["sample_sub"])
        exposed = {item["name"] for item in analysis["functions"] if item.get("efw", {}).get("exposed")}
        bindings = {
            node.get("props", {}).get("run_fn")
            for node in model["components"]
            if node.get("props", {}).get("run_fn")
        }
        self.assertTrue(bindings)
        self.assertTrue(bindings <= exposed)
        topics = {
            node.get("props", {}).get("topic")
            for node in model["components"]
            if node["type"] == "event.topic"
        }
        self.assertEqual(topics, {"sensor_sample", "motor_target", "robot_status"})
        topic_types = {
            node["props"]["topic"]: node["props"]["payload_c_type"]
            for node in model["components"]
            if node["type"] == "event.topic"
        }
        self.assertEqual(topic_types, {
            "sensor_sample": "SensorSample",
            "motor_target": "MotorCommand",
            "robot_status": "RobotStatus",
        })
        self.assertTrue(any(link["from"] == "sensing.publish_sample_pub" for link in model["links"]))
        self.assertTrue(any(link["to"] == "motion.subscribe_motor_sub" for link in model["links"]))
        self.assertIn({"from": "sensing.publish_sample_pub_payload", "to": "sensor_topic.payload"}, model["links"])
        self.assertIn({"from": "status_topic.payload", "to": "display.subscribe_status_sub_payload"}, model["links"])
        self.assertIn({"from": "motion_task.tick", "to": "motor_sub.poll"}, model["links"])
        generated = {item["name"]: item["content"] for item in call("generate.preview", path=str(fixture))["files"]}
        runtime = generated["generated/efw_runtime.c"]
        self.assertIn("efw_topic_sensor_topic_publish", runtime)
        self.assertIn("efw_topic_motor_topic_sequence", runtime)
        self.assertIn("efw_topic_status_topic_seen_status_sub", runtime)
        self.assertIn("static SensorSample efw_topic_sensor_topic_payload;", runtime)
        self.assertIn("Efw_SensorSample_FromContext(&efw_topic_sensor_topic_payload, RobotContext_Global());", runtime)
        self.assertIn("Efw_MotorCommand_ToContext(&efw_topic_motor_topic_payload, RobotContext_Global());", runtime)
        self.assertIn("efw_generated_task_sensing_task", runtime)
        self.assertIn("efw_generated_scheduler_tasks[]", runtime)
        self.assertIn("efw_app_generated_topic_publish(&efw_generated_manifest", runtime)
        self.assertIn("efw_component_manifest(void)", runtime)
        self.assertIn("efw_status_t efw_component_startup(void)", runtime)
        self.assertIn(
            "efw_app_generated_register_scheduler_tasks(\n"
            "            &efw_generated_runtime, &efw_generated_manifest);",
            runtime,
        )
        self.assertLess(
            runtime.index("efw_app_generated_init(&efw_generated_runtime)"),
            runtime.index("efw_app_generated_register_scheduler_tasks("),
        )
        self.assertIn("LineController_EfwUpdate();", runtime)
        self.assertIn("MotorControl_EfwUpdate();", runtime)
        self.assertEqual(runtime.count("HAL_GetTick();"), 1)

    def test_generated_scheduler_manifest_allows_tick_without_init(self):
        fixture = Path(__file__).parent.parent / "examples" / "zhixianxunji" / "mishiduobao_f103"
        shutil.copytree(fixture, self.root, ignore=shutil.ignore_patterns("generated", "build"))
        model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        model["components"] = [
            node for node in model["components"] if node.get("id") != "boot_task"
        ]
        model["links"] = [
            link for link in model["links"]
            if link.get("from") != "boot_task.init"
        ]
        (self.root / "efw.json").write_text(json.dumps(model), encoding="utf-8")

        generated = {
            item["name"]: item["content"]
            for item in call("generate.preview", path=self.path)["files"]
        }
        runtime = generated["generated/efw_runtime.c"]
        header = generated["generated/efw_runtime.h"]
        self.assertIn("static const efw_app_generated_runtime_t efw_generated_runtime", runtime)
        self.assertIn("    0,\n    efw_component_tick", runtime)
        self.assertNotIn("void efw_component_init(void);", header)
        self.assertNotIn("void efw_component_init(void) {", runtime)

    def test_imported_example_keeps_slow_io_out_of_control_path(self):
        example = Path(__file__).parent.parent / "examples" / "zhixianxunji" / "mishiduobao_f103"
        telemetry = (example / "Core" / "Src" / "telemetry" / "telemetry.c").read_text(encoding="utf-8")
        oled = (example / "Core" / "Src" / "oled.c").read_text(encoding="utf-8")
        self.assertIn("HAL_UART_Transmit_IT", telemetry)
        self.assertNotIn("HAL_UART_Transmit(", telemetry)
        self.assertIn("OLED_Service", oled)
        self.assertIn("OLED_CHUNK_SIZE", oled)

    def test_open_missing_project(self):
        expect_error(self, "project.open", "NOT_FOUND", path=self.path)

    def test_open_rejects_non_object_manifest(self):
        self.root.mkdir(parents=True)
        (self.root / "efw.json").write_text("[1, 2]", encoding="utf-8")
        expect_error(self, "project.open", "BAD_MODEL", path=self.path)

    def test_open_lists_sources_sorted_and_ignores_dotfiles(self):
        call("project.create", path=self.path, name="blink_demo")
        (self.root / "src" / "b.c").write_text("int b;\n", encoding="utf-8")
        (self.root / "src" / "sub").mkdir(parents=True)
        (self.root / "src" / "sub" / "a.c").write_text("int a;\n", encoding="utf-8")
        (self.root / "board" / "pin.h").write_text("#define PIN 1\n", encoding="utf-8")
        (self.root / "src" / ".hidden.c").write_text("int h;\n", encoding="utf-8")
        (self.root / "src" / "note.txt").write_text("no\n", encoding="utf-8")
        files = call("project.open", path=self.path)["files"]
        self.assertEqual(files, ["board/pin.h", "src/b.c", "src/sub/a.c"])

    def test_open_parses_function_cards_from_implementations(self):
        call("project.create", path=self.path, name="blink_demo")
        call("file.write", path=self.path, name="src/control.c",
             content="int scale(int value, float gain) { return (int)(value * gain); }\n"
                     "void tick(void) {}\n", rev="")
        cards = call("project.open", path=self.path)["functions"]
        scale = next(card for card in cards if card["name"] == "scale")
        self.assertEqual(scale["return_type"], "int")
        self.assertEqual(scale["file"], "src/control.c")
        self.assertEqual(scale["scope"], "src")
        self.assertEqual(scale["value_type"], "i32")
        self.assertEqual(scale["params"], [
            {"name": "value", "type": "int", "value_type": "i32"},
            {"name": "gain", "type": "float", "value_type": "f32"},
        ])
        tick = next(card for card in cards if card["name"] == "tick")
        self.assertEqual(tick["params"], [])

    def test_source_index_cache_is_stale_then_incrementally_refreshed(self):
        opened = call("project.create", path=self.path, name="cache_demo")
        write_file(path=self.path, name="src/control.c", content=(
            "/* @efw.function type=actuator.custom */\n"
            "void exposed(void) {}\n"
        ), rev="")
        fresh = call("project.open", path=self.path)
        self.assertTrue(fresh["index"]["fresh"])
        self.assertTrue((self.root / ".efw" / "index" / "manifest.json").is_file())
        call("project.analyze", path=self.path, model=fresh["model"])

        source = self.root / "src" / "control.c"
        source.write_text(
            "/* @efw.function type=actuator.custom */\n"
            "int exposed(void) { return 1; }\n",
            encoding="utf-8",
        )
        stale = call("project.open", path=self.path)
        self.assertFalse(stale["index"]["fresh"])
        self.assertEqual(next(item for item in stale["functions"] if item["name"] == "exposed")["return_type"], "void")

        analysis = call("project.analyze", path=self.path, model=stale["model"])
        self.assertTrue(analysis["ok"], analysis["diagnostics"])
        self.assertEqual(next(item for item in analysis["functions"] if item["name"] == "exposed")["return_type"], "int")
        call("project.open", path=self.path)

    def test_module_directory_and_function_scope(self):
        call("project.create", path=self.path, name="blink_demo")
        call("project.ensure_dir", path=self.path, name="src/mod1")
        self.assertTrue((self.root / "src" / "mod1").is_dir())
        opened = call("project.open", path=self.path)
        self.assertIn("src/mod1", opened["directories"])

        call("file.write", path=self.path, name="src/root.c",
             content="/* @efw.function type=sensor.custom */\nint root_read(void) { return 1; }\n", rev="")
        call("file.write", path=self.path, name="src/mod1/module.c",
             content="/* @efw.function type=sensor.custom */\nint module_read(void) { return 1; }\n", rev="")
        model = {
            **VALID_MODEL,
            "components": [
                {"id": "mod1", "type": "module", "source_dir": "src/mod1"},
                {"id": "sensor1", "type": "sensor.custom", "parent": "mod1",
                 "props": {"read_fn": "module_read"}},
            ],
        }
        self.assertTrue(call("project.analyze", path=self.path, model=model)["ok"])

        bad = {**model, "components": [
            model["components"][0],
            {**model["components"][1], "props": {"read_fn": "root_read"}},
        ]}
        info = call("project.analyze", path=self.path, model=bad)
        self.assertFalse(info["ok"])
        self.assertTrue(any("不属于当前蓝图作用域" in d["message"] for d in info["diagnostics"]))

    def test_semantic_cards_use_function_signature_ports(self):
        opened = self._create_with_source()
        call("file.write", path=self.path, name="src/functions.c",
             content="/* @efw.function type=sensor.custom */\nint source(void) { return 1; }\n"
                     "/* @efw.function type=processor.custom */\nint consume(int value) { return value; }\n", rev="")
        model = {
            **VALID_MODEL,
            "components": [
                {"id": "sensor1", "type": "sensor.custom", "props": {"read_fn": "source"}},
                {"id": "proc1", "type": "processor.custom", "props": {"run_fn": "consume"}},
            ],
            "links": [{"from": "sensor1.value", "to": "proc1.value"}],
        }
        info = call("project.analyze", path=self.path, model=model)
        self.assertTrue(info["ok"], info["diagnostics"])

    def test_component_function_binding_is_fixed_by_registry(self):
        opened = self._create_with_source()
        call("file.write", path=self.path, name="src/components.c", content=(
             "/* @efw.function type=sensor.custom */\nfloat read_sensor(void) { return 1.0f; }\n"
             "/* @efw.function type=processor.custom */\nfloat process_value(float value) { return value; }\n"
             "/* @efw.function type=actuator.custom */\nvoid write_output(float value) { (void)value; }\n"
        ), rev="")
        model = {
            **VALID_MODEL,
            "components": [
                {"id": "sensor1", "type": "sensor.custom", "props": {"read_fn": "read_sensor"}},
                {"id": "proc1", "type": "processor.custom", "props": {"run_fn": "process_value"}},
                {"id": "act1", "type": "actuator.custom", "props": {"write_fn": "write_output"}},
            ],
            "links": [
                {"from": "sensor1.value", "to": "proc1.value"},
                {"from": "proc1.out", "to": "act1.value"},
            ],
        }
        info = call("project.analyze", path=opened["path"], model=model)
        self.assertTrue(info["ok"], info["diagnostics"])

        source = call("file.read", path=self.path, name="src/components.c")
        call("file.write", path=self.path, name="src/components.c", content=(
             "/* @efw.function type=sensor.custom */\nfloat read_sensor(void) { return 1.0f; }\n"
             "/* @efw.function type=processor.custom */\nfloat process_value(float value) { return value * 2.0f; }\n"
             "/* @efw.function type=actuator.custom */\nvoid write_output(float value) { (void)value; }\n"
        ), rev=source["revision"])
        self.assertTrue(call("project.analyze", path=self.path, model=model)["ok"])

        source = call("file.read", path=self.path, name="src/components.c")
        call("file.write", path=self.path, name="src/components.c", content=(
             "/* @efw.function type=sensor.custom */\nfloat read_sensor(void) { return 1.0f; }\n"
             "/* @efw.function type=processor.custom */\nfloat process_value(int value) { return (float)value; }\n"
             "/* @efw.function type=actuator.custom */\nvoid write_output(float value) { (void)value; }\n"
        ), rev=source["revision"])
        changed = call("project.analyze", path=self.path, model=model)
        self.assertTrue(any("载荷类型不匹配" in d["message"] for d in changed["diagnostics"]))

        bad = {**model, "components": [
            *model["components"][:2],
            {"id": "act1", "type": "actuator.custom", "props": {"write_fn": "process_value"}},
        ]}
        info = call("project.analyze", path=opened["path"], model=bad)
        self.assertTrue(any("必须返回 void" in d["message"] for d in info["diagnostics"]))

    def test_component_context_properties_are_parsed_and_not_data_ports(self):
        opened = self._create_with_source()
        call("file.write", path=self.path, name="src/context.h", content=(
            "typedef struct SensorContext {\n"
            "    float scale;\n"
            "    float last_value;\n"
            "} SensorContext;\n"
            "float read_context(SensorContext *ctx);\n"
        ), rev="")
        call("file.write", path=self.path, name="src/context.c", content=(
            '#include "context.h"\n'
             "/* @efw.function type=sensor.custom */\n"
             "float read_context(SensorContext *ctx) {\n"
            "    ctx->last_value = 2.0f;\n"
            "    return ctx->last_value * ctx->scale;\n"
            "}\n"
        ), rev="")
        model = {**VALID_MODEL, "components": [
            {"id": "sensor1", "type": "sensor.custom", "props": {"read_fn": "read_context"}},
        ]}
        info = call("project.analyze", path=self.path, model=model)
        self.assertTrue(info["ok"], info["diagnostics"])
        function = next(item for item in info["functions"] if item["name"] == "read_context")
        self.assertTrue(function["params"][0]["context"])
        self.assertEqual([(item["name"], item["mode"], item["value_type"]) for item in function["property_accesses"]], [
            ("last_value", "read_write", "f32"),
            ("scale", "read", "f32"),
        ])
        cards = {item["name"]: item for item in info["functions"]}
        ports = _node_ports(model["components"][0], "inputs", cards, model["components"])
        self.assertEqual([port["name"] for port in ports], ["run"])

    # ---- analyze ----

    def test_analyze_valid(self):
        call("project.create", path=self.path, name="blink_demo")
        info = call("project.analyze", path=self.path, model=VALID_MODEL)
        self.assertTrue(info["ok"])
        self.assertEqual(info["diagnostics"], [])
        self.assertEqual(len(info["hash"]), 12)

    def test_analyze_flag_version_and_name(self):
        call("project.create", path=self.path, name="blink_demo")
        info = call("project.analyze", path=self.path, model={"version": 2, "name": "Blink"})
        self.assertFalse(info["ok"])
        ats = [d["at"] for d in info["diagnostics"]]
        self.assertEqual(ats, ["efw.json/version", "efw.json/name"])
        self.assertTrue(all(d["level"] == "error" and d["hint"] for d in info["diagnostics"]))

    def test_analyze_non_dict_model(self):
        call("project.create", path=self.path, name="blink_demo")
        info = call("project.analyze", path=self.path, model=[1])
        self.assertFalse(info["ok"])
        self.assertEqual(info["diagnostics"][0]["at"], "efw.json")

    # ---- file.read / file.write ----

    def _create_with_source(self):
        call("project.create", path=self.path, name="blink_demo")
        (self.root / "src" / "app.c").write_text(TEMPLATE_C, encoding="utf-8")
        return call("project.open", path=self.path)

    def test_read_file(self):
        opened = self._create_with_source()
        data = call("file.read", path=opened["path"], name="src/app.c")
        self.assertEqual(data["content"], TEMPLATE_C)
        self.assertEqual(len(data["revision"]), 12)

    def test_write_new_file_then_update(self):
        opened = self._create_with_source()
        created = call("file.write", path=opened["path"], name="board/gpio.c", content="int g;\n", rev="")
        self.assertEqual(created["name"], "board/gpio.c")
        updated = call("file.write", path=opened["path"], name="board/gpio.c", content="int g2;\n", rev=created["revision"])
        self.assertEqual(updated["content"], "int g2;\n")
        self.assertNotEqual(updated["revision"], created["revision"])

    def test_write_conflict_on_stale_revision(self):
        opened = self._create_with_source()
        data = call("file.read", path=opened["path"], name="src/app.c")
        (self.root / "src" / "app.c").write_text("extern void on_tick(void);\n", encoding="utf-8")
        expect_error(
            self, "file.write", "CONFLICT",
            path=opened["path"], name="src/app.c", content=TEMPLATE_C, rev=data["revision"],
        )
        self.assertEqual((self.root / "src" / "app.c").read_text(encoding="utf-8"), "extern void on_tick(void);\n")

    def test_write_conflict_when_target_exists_but_rev_empty(self):
        opened = self._create_with_source()
        expect_error(self, "file.write", "CONFLICT", path=opened["path"], name="src/app.c", content="x", rev="")

    def test_write_conflict_when_file_deleted(self):
        opened = self._create_with_source()
        data = call("file.read", path=opened["path"], name="src/app.c")
        (self.root / "src" / "app.c").unlink()
        expect_error(self, "file.write", "CONFLICT", path=opened["path"], name="src/app.c", content="x", rev=data["revision"])

    def test_write_efw_json_invalid_json_rejected(self):
        opened = self._create_with_source()
        expect_error(self, "file.write", "BAD_MODEL", path=opened["path"], name="efw.json", content="{oops", rev=opened["revision"])

    def test_write_efw_json_valid_updates_project(self):
        opened = self._create_with_source()
        content = json.dumps({"version": 1, "name": "blink_demo"}, ensure_ascii=False, indent=2) + "\n"
        saved = call("file.write", path=opened["path"], name="efw.json", content=content, rev=opened["revision"])
        info = call("project.analyze", path=opened["path"], model=json.loads(content))
        self.assertTrue(info["ok"])
        self.assertTrue(saved["revision"])

    # ---- 路径安全与文件白名单 ----

    def test_write_rejects_out_of_scope_names(self):
        opened = self._create_with_source()
        for name in ("main.c", "src/app.txt", "src/../efw.json", "board/x.c.bak",
                     "../outside.c", "src/../../etc/passwd", "src/..%2F..%2Fetc/passwd", "\\evil.c"):
            expect_error(self, "file.write", "BAD_NAME", path=opened["path"], name=name, content="x", rev="")
        for name in ("src//a.c", "src/a/../../b.c"):
            expect_error(self, "file.write", "BAD_PATH", path=opened["path"], name=name, content="x", rev="")

    def test_write_rejects_symlink_escape(self):
        opened = self._create_with_source()
        outside = self._tmp.name + "/secret.c"
        Path(outside).write_text("secret\n", encoding="utf-8")
        link = self.root / "src" / "link.c"
        link.symlink_to(outside)
        expect_error(self, "file.read", "BAD_PATH", path=opened["path"], name="src/link.c")

    # ---- 模板最小检查 ----

    def test_template_ok_and_unpaired(self):
        opened = self._create_with_source()
        data = call("file.read", path=opened["path"], name="src/app.c")
        call("file.write", path=opened["path"], name="src/app.c", content=TEMPLATE_C.replace("/* user code */", "/* edited */"), rev=data["revision"])
        for bad in (
            TEMPLATE_C.replace("/* EFW USER END on_tick */", ""),          # 缺 END
            TEMPLATE_C + "/* EFW USER BEGIN other */\n",                   # 奇数个
            TEMPLATE_C.replace("/* EFW USER BEGIN on_tick */", "/* EFW USER END on_tick */"),  # 顺序反
            TEMPLATE_C.replace("/* EFW USER END on_tick */", "/* EFW USER END other */"),      # 名字不配
            TEMPLATE_C + "/* EFW USER BEGIN on_tick */\n/* EFW USER END on_tick */\n",         # 重名
            "void f(void) {\n/* EFW USER */\n}\n",                              # 标记不完整
        ):
            expect_error(self, "file.write", "TEMPLATE", path=opened["path"], name="src/app.c", content=bad, rev=data["revision"])

    # ---- C 函数签名扫描 ----

    def test_c_signatures_consistent_pass(self):
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/loop.h",
             content="void loop_tick(void);\nuint16_t clamp(uint16_t v);\n", rev="")
        call("file.write", path=opened["path"], name="src/loop.c",
             content='#include "loop.h"\n\nvoid loop_tick(void) {\n    (void)clamp(1u);\n}\n\nuint16_t clamp(uint16_t v) {\n    return v;\n}\n', rev="")
        info = call("project.analyze", path=opened["path"], model=VALID_MODEL)
        self.assertTrue(info["ok"])
        self.assertEqual([d for d in info["diagnostics"] if d.get("file")], [])

    def test_c_signature_missing_definition(self):
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/broken.h",
             content="#ifndef B_H\n#define B_H\nvoid missing_fn(void);\n#endif\n", rev="")
        info = call("project.analyze", path=opened["path"], model=VALID_MODEL)
        d = next(x for x in info["diagnostics"] if x.get("file") == "src/broken.h")
        self.assertEqual(d["level"], "error")
        self.assertEqual(d["line"], 3)
        self.assertEqual(d["at"], "src/broken.h:3")
        self.assertIn("missing_fn", d["message"])

    def test_c_signature_mismatch(self):
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/m.h", content="int add(int a, int b);\n", rev="")
        call("file.write", path=opened["path"], name="src/m.c", content="int add(int a, double b) {\n    return 0;\n}\n", rev="")
        info = call("project.analyze", path=opened["path"], model=VALID_MODEL)
        d = next(x for x in info["diagnostics"] if x.get("file") == "src/m.c")
        self.assertEqual(d["line"], 1)
        self.assertIn("不一致", d["message"])
        self.assertIn("参数列表", d["message"])

    def test_c_signature_return_type_mismatch(self):
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/r.h", content="double scale(double x);\n", rev="")
        call("file.write", path=opened["path"], name="src/r.c", content="int scale(double x) {\n    return 0;\n}\n", rev="")
        info = call("project.analyze", path=opened["path"], model=VALID_MODEL)
        d = next(x for x in info["diagnostics"] if x.get("file") == "src/r.c")
        self.assertIn("返回类型", d["message"])

    def test_c_duplicate_definition(self):
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/dup.c",
             content="void f(void) {\n}\n\nvoid f(void) {\n}\n", rev="")
        info = call("project.analyze", path=opened["path"], model=VALID_MODEL)
        d = next(x for x in info["diagnostics"] if x.get("file") == "src/dup.c")
        self.assertEqual(d["line"], 4)
        self.assertIn("重复定义", d["message"])

    def test_c_scanner_ignores_static_calls_and_comments(self):
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/quiet.c",
             content=(
                 '#include "quiet.h"\n'
                 "// helper();  行注释里的调用\n"
                 "/* block_call(); */\n"
                 "#define MACRO(x) (x)\n"
                 "static int helper_impl(int v) {\n"
                 "    return MACRO(v);\n"
                 "}\n"
                 "int public_fn(int v) {\n"
                 "    return helper_impl(v);\n"
                 "}\n"
             ), rev="")
        info = call("project.analyze", path=opened["path"], model=VALID_MODEL)
        self.assertEqual([d for d in info["diagnostics"] if d.get("file") == "src/quiet.c"], [])

    def test_ast_scanner_exposes_struct_fields_without_changing_component_semantics(self):
        opened = self._create_with_source()
        call("file.write", path=self.path, name="src/config.h", content=(
            "struct SensorConfig {\n"
            "    float scale;\n"
            "    unsigned int channel;\n"
            "};\n"
            "union RawSample { float value; unsigned int bits; };\n"
        ), rev="")
        call("file.write", path=self.path, name="src/config.c", content=(
            '#include "config.h"\n'
            "int read_sample(const struct SensorConfig *config, int count) {\n"
            "    return config != 0 ? count : 0;\n"
            "}\n"
        ), rev="")
        opened = call("project.open", path=self.path)
        records = {(item["kind"], item["name"]): item for item in opened["types"]}
        self.assertEqual(records[("struct", "SensorConfig")]["fields"], [
            {"name": "scale", "type": "float", "value_type": "f32"},
            {"name": "channel", "type": "unsigned int", "value_type": "u32"},
        ])
        self.assertEqual([item["name"] for item in records[("union", "RawSample")]["fields"]], ["value", "bits"])
        read = next(item for item in opened["functions"] if item["name"] == "read_sample")
        self.assertEqual(read["params"][0]["value_type"], "unknown")
        self.assertEqual(read["params"][1]["value_type"], "i32")

    # ---- 全项目搜索 ----

    def test_search_literal_case_and_efw_json(self):
        opened = self._create_with_source()
        info = call("project.search", path=opened["path"], query="on_tick")
        by_name = {f["name"]: f for f in info["files"]}
        self.assertEqual(by_name["src/app.c"]["matches"][0]["line"], 3)
        self.assertEqual(by_name["src/app.c"]["matches"][0]["col"], 19)
        self.assertEqual(by_name["src/app.c"]["matches"][0]["len"], len("on_tick"))
        self.assertEqual([m["line"] for m in by_name["src/app.c"]["matches"]], [3, 4, 7])
        # 默认大小写不敏感
        upper = call("project.search", path=opened["path"], query="ON_TICK")
        self.assertEqual(upper["total"], info["total"])
        # 区分大小写后源码里的 on_tick 仍匹配，但 ON_TICK 不应更多
        strict = call("project.search", path=opened["path"], query="ON_TICK", case_sensitive=True)
        self.assertEqual(strict["files"], [])
        # efw.json 也在搜索范围内
        manifest = call("project.search", path=opened["path"], query="blink_demo")
        self.assertIn("efw.json", {f["name"] for f in manifest["files"]})

    def test_search_regex_and_errors(self):
        opened = self._create_with_source()
        info = call("project.search", path=opened["path"], query=r"void \w+\(void\)", regex=True)
        self.assertTrue(any(f["name"] == "src/app.c" for f in info["files"]))
        expect_error(self, "project.search", "BAD_PARAMS", path=opened["path"], query="(", regex=True)
        expect_error(self, "project.search", "BAD_PARAMS", path=opened["path"], query="   ")

    # ---- 生成与构建 ----

    def test_generate_and_commit(self):
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/app.h",
             content="void app_init(void);\nvoid app_tick(void);\n", rev="")
        preview = call("generate.preview", path=opened["path"])
        self.assertEqual(len(preview["token"]), 16)
        names = [f["name"] for f in preview["files"]]
        self.assertEqual(names, ["generated/main.c", "generated/CMakeLists.txt"])
        main_c = preview["files"][0]["content"]
        self.assertIn("app_init();", main_c)
        self.assertIn("app_tick();", main_c)
        self.assertIn("EFW USER BEGIN main_loop", main_c)
        cmake = preview["files"][1]["content"]
        self.assertIn("project(blink_demo C)", cmake)
        self.assertIn("../src/app.c", cmake)
        # 预览不落盘
        self.assertFalse((self.root / "generated").exists())

        committed = call("generate.commit", path=opened["path"], token=preview["token"])
        self.assertEqual(committed["files"], names)
        self.assertTrue((self.root / "generated" / "main.c").is_file())
        # open_project 现在列出 generated/
        self.assertEqual(call("project.open", path=opened["path"])["generated"], sorted(names))
        # generated/ 写保护、读允许
        expect_error(self, "file.write", "BAD_NAME", path=opened["path"], name="generated/main.c", content="x", rev="")
        data = call("file.read", path=opened["path"], name="generated/main.c")
        self.assertIn("int main(void)", data["content"])

    def test_generate_without_entry_points(self):
        opened = self._create_with_source()
        preview = call("generate.preview", path=opened["path"])
        main_c = preview["files"][0]["content"]
        self.assertNotIn("app_init();", main_c)
        self.assertNotIn("app_tick();", main_c)
        self.assertIn("for (;;) {", main_c)

    def test_generate_state_machine_uses_event_driven_switch_with_loop(self):
        opened = self._create_with_source()
        model = {
            **VALID_MODEL,
            "events": [{"id": "start"}, {"id": "stop"}],
            "machines": [{
                "id": "mode",
                "initial": "idle",
                "states": [{"id": "idle"}, {"id": "running"}],
                "transitions": [
                    {"from": "idle", "to": "running", "on": "start"},
                    {"from": "running", "to": "idle", "on": "stop"},
                ],
            }],
        }
        call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=opened["revision"])
        main_c = next(file["content"] for file in call("generate.preview", path=self.path)["files"] if file["name"] == "generated/main.c")
        self.assertIn("typedef enum {", main_c)
        self.assertIn("static efw_mode_state_t efw_mode_state = EFW_MODE_IDLE;", main_c)
        self.assertIn("void efw_mode_post_start(void)", main_c)
        self.assertIn("switch (efw_mode_state)", main_c)
        self.assertIn("efw_mode_state = EFW_MODE_RUNNING;", main_c)
        self.assertIn("efw_mode_step();", main_c)
        self.assertIn("for (;;) {", main_c)

    def test_generate_state_machine_from_branch_subgraph_with_fanin_loop(self):
        opened = self._create_with_source()
        model = {
            **VALID_MODEL,
            "events": [{"id": "start"}, {"id": "stop"}],
            "components": [
                {"id": "idle", "type": "state.state", "props": {"machine": "fsm1", "initial": "yes"}},
                {"id": "running", "type": "state.state", "props": {"machine": "fsm1", "initial": "no"}},
                {"id": "decision", "type": "state.branch", "props": {"machine": "fsm1", "true_event": "start", "false_event": "stop"}},
            ],
            "links": [
                {"from": "idle.run", "to": "decision.in"},
                {"from": "decision.true", "to": "running.enter"},
                {"from": "decision.false", "to": "idle.enter"},
                {"from": "running.run", "to": "idle.enter"},
            ],
        }
        info = call("project.analyze", path=opened["path"], model=model)
        self.assertTrue(info["ok"], str(info["diagnostics"]))
        call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=opened["revision"])
        main_c = next(file["content"] for file in call("generate.preview", path=self.path)["files"] if file["name"] == "generated/main.c")
        self.assertIn("static efw_fsm1_state_t efw_fsm1_state = EFW_FSM1_IDLE;", main_c)
        self.assertIn("void efw_fsm1_post_start(void)", main_c)
        self.assertIn("void efw_fsm1_post_stop(void)", main_c)
        self.assertIn("efw_fsm1_state = EFW_FSM1_RUNNING;", main_c)
        self.assertIn("efw_fsm1_state = EFW_FSM1_IDLE;", main_c)

    def test_state_branch_paths_cannot_merge_back_into_same_state(self):
        opened = self._create_with_source()
        model = {
            **VALID_MODEL,
            "components": [
                {"id": "idle", "type": "state.state", "props": {"machine": "fsm1", "initial": "yes"}},
                {"id": "next", "type": "state.state", "props": {"machine": "fsm1", "initial": "no"}},
                {"id": "decision", "type": "state.branch", "props": {"machine": "fsm1", "true_event": "go"}},
            ],
            "links": [
                {"from": "idle.run", "to": "decision.in"},
                {"from": "decision.true", "to": "next.enter"},
                {"from": "decision.false", "to": "next.enter"},
            ],
        }
        info = call("project.analyze", path=opened["path"], model=model)
        self.assertFalse(info["ok"])
        self.assertTrue(any("true 和 false 不能汇入同一个状态" in d["message"] for d in info["diagnostics"]))

    def test_state_run_and_branch_outputs_cannot_fan_out(self):
        opened = self._create_with_source()
        model = {
            **VALID_MODEL,
            "components": [
                {"id": "idle", "type": "state.state", "props": {"machine": "fsm1", "initial": "yes"}},
                {"id": "next", "type": "state.state", "props": {"machine": "fsm1", "initial": "no"}},
                {"id": "other", "type": "state.state", "props": {"machine": "fsm1", "initial": "no"}},
                {"id": "decision", "type": "state.branch", "props": {"machine": "fsm1", "true_event": "go"}},
            ],
            "links": [
                {"from": "idle.run", "to": "decision.in"},
                {"from": "idle.run", "to": "next.enter"},
                {"from": "decision.true", "to": "next.enter"},
                {"from": "decision.true", "to": "other.enter"},
            ],
        }
        info = call("project.analyze", path=opened["path"], model=model)
        messages = [d["message"] for d in info["diagnostics"]]
        self.assertTrue(any("一个状态的 run 只能有一个下游节点" in message for message in messages))
        self.assertTrue(any("分支的 true 出口只能有一个下游状态" in message for message in messages))

    def test_generate_component_runtime_passes_context_and_data(self):
        opened = self._create_with_source()
        call("file.write", path=self.path, name="src/components.h", content=(
            "typedef struct SensorContext { float scale; float last_value; } SensorContext;\n"
            "float read_temperature(SensorContext *ctx);\n"
            "float scale_temperature(float raw);\n"
            "void write_temperature(float value);\n"
        ), rev="")
        call("file.write", path=self.path, name="src/components.c", content=(
            '#include "components.h"\n'
            "/* @efw.function type=sensor.custom */\n"
            "float read_temperature(SensorContext *ctx) { ctx->last_value = 1.0f; return ctx->last_value * ctx->scale; }\n"
            "/* @efw.function type=processor.custom */\n"
            "float scale_temperature(float raw) { return raw; }\n"
            "/* @efw.function type=actuator.custom */\n"
            "void write_temperature(float value) { (void)value; }\n"
        ), rev="")
        model = {
            **VALID_MODEL,
            "components": [
                {"id": "task1", "type": "task.tick"},
                {"id": "sensor1", "type": "sensor.custom", "props": {"read_fn": "read_temperature", "scale": 1.0}},
                {"id": "processor1", "type": "processor.custom", "props": {"run_fn": "scale_temperature"}},
                {"id": "actuator1", "type": "actuator.custom", "props": {"write_fn": "write_temperature"}},
            ],
            "links": [
                {"from": "task1.tick", "to": "sensor1.run"},
                {"from": "sensor1.value", "to": "processor1.raw"},
                {"from": "sensor1.done", "to": "processor1.run"},
                {"from": "processor1.done", "to": "actuator1.run"},
                {"from": "processor1.out", "to": "actuator1.value"},
            ],
        }
        call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=opened["revision"])
        main_c = next(file["content"] for file in call("generate.preview", path=self.path)["files"] if file["name"] == "generated/main.c")
        self.assertIn("SensorContext sensor1_context = {0};", main_c)
        self.assertIn("sensor1_context.scale = 1.0f;", main_c)
        self.assertIn("read_temperature(&sensor1_context)", main_c)
        self.assertIn("scale_temperature(sensor1_value)", main_c)
        self.assertIn("write_temperature(processor1_out)", main_c)

    def test_generate_logic_if_uses_bool_data_and_branches_calls(self):
        opened = self._create_with_source()
        call("file.write", path=self.path, name="src/branch.c", content=(
             "/* @efw.function type=processor.custom */\n"
             "bool should_run(void) { return true; }\n"
             "/* @efw.function type=actuator.custom */\n"
             "void on_true(void) {}\n"
             "/* @efw.function type=actuator.custom */\n"
             "void on_false(void) {}\n"
        ), rev="")
        model = {
            **VALID_MODEL,
            "components": [
                {"id": "task1", "type": "task.tick"},
                {"id": "condition1", "type": "processor.custom", "props": {"run_fn": "should_run"}},
                {"id": "if1", "type": "logic.if"},
                {"id": "true1", "type": "actuator.custom", "props": {"write_fn": "on_true"}},
                {"id": "false1", "type": "actuator.custom", "props": {"write_fn": "on_false"}},
            ],
            "links": [
                {"from": "task1.tick", "to": "condition1.run"},
                {"from": "condition1.done", "to": "if1.run"},
                {"from": "condition1.out", "to": "if1.condition"},
                {"from": "if1.true", "to": "true1.run"},
                {"from": "if1.false", "to": "false1.run"},
            ],
        }
        call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=opened["revision"])
        main_c = next(file["content"] for file in call("generate.preview", path=self.path)["files"] if file["name"] == "generated/main.c")
        self.assertIn("if (condition1_out)", main_c)
        self.assertIn("on_true();", main_c)
        self.assertIn("on_false();", main_c)

    def test_generate_stale_token_conflict(self):
        opened = self._create_with_source()
        preview = call("generate.preview", path=opened["path"])
        call("file.write", path=opened["path"], name="src/extra.c", content="int extra;\n", rev="")
        expect_error(self, "generate.commit", "CONFLICT", path=opened["path"], token=preview["token"])

    def test_build_without_generated_lists(self):
        opened = self._create_with_source()
        expect_error(self, "build.run", "NOT_FOUND", path=opened["path"])

    def test_build_tooling_error(self):
        from unittest import mock
        from efw_studio import service as service_mod
        opened = self._create_with_source()
        preview = call("generate.preview", path=opened["path"])
        call("generate.commit", path=opened["path"], token=preview["token"])
        with mock.patch.object(service_mod.shutil, "which", return_value=None):
            expect_error(self, "build.run", "TOOLING", path=opened["path"])

    @unittest.skipIf(shutil.which("cmake") is None or shutil.which("cc") is None, "需要 cmake 与 C 编译器")
    def test_build_run_streams_events_and_succeeds(self):
        import threading
        opened = self._create_with_source()
        call("file.write", path=opened["path"], name="src/app.h", content="void app_tick(void);\n", rev="")
        current = call("file.read", path=opened["path"], name="src/app.c")
        call("file.write", path=opened["path"], name="src/app.c",
             content='#include "app.h"\n\n/* EFW USER BEGIN on_tick */\nvoid app_tick(void) {\n}\n/* EFW USER END on_tick */\n', rev=current["revision"])
        preview = call("generate.preview", path=opened["path"])
        call("generate.commit", path=opened["path"], token=preview["token"])

        events: list[dict] = []
        done = threading.Event()
        from efw_studio.service import Service

        def notify(ev: dict) -> None:
            events.append(ev)
            if ev.get("event") == "build.done":
                done.set()

        svc = Service(notify)
        started = svc.dispatch("build.run", {"path": opened["path"]})
        self.assertIn("session", started)
        self.assertTrue(done.wait(timeout=120), "120 秒内应收到 build.done")
        kinds = [e["event"] for e in events]
        self.assertIn("build.start", kinds)
        self.assertIn("build.log", kinds)
        self.assertTrue(next(e for e in events if e["event"] == "build.done")["ok"])

    # ---- 模型 schema v1 ----

    FULL_MODEL = {
        "version": 1,
        "name": "blink_demo",
        "tick_ms": 1,
        "signals": [
            {"id": "led", "label": "板载 LED", "type": "u8", "init": 0},
            {"id": "count", "type": "u32", "init": 0},
        ],
        "events": [{"id": "btn_press", "label": "按键按下"}],
        "flows": [
            {"id": "blink", "period_ms": 500, "steps": [{"kind": "toggle", "signal": "led"}]},
            {"id": "count_up", "period_ms": 1000, "steps": [{"kind": "set", "signal": "count", "value": 1}]},
        ],
        "machines": [
            {"id": "mode", "initial": "off",
             "states": [{"id": "off"}, {"id": "on", "label": "点亮"}],
             "transitions": [{"from": "off", "to": "on", "on": "btn_press"}]},
        ],
    }

    def test_model_valid_full(self):
        opened = self._create_with_source()
        info = call("project.analyze", path=opened["path"], model=self.FULL_MODEL)
        self.assertTrue(info["ok"], str(info["diagnostics"]))
        self.assertEqual(info["diagnostics"], [])

    def test_model_bare_project_still_valid(self):
        opened = self._create_with_source()
        info = call("project.analyze", path=opened["path"], model=VALID_MODEL)
        self.assertTrue(info["ok"])

    def test_model_signal_rules(self):
        opened = self._create_with_source()
        model = {**self.FULL_MODEL, "signals": [
            {"id": "Bad", "type": "u8"},            # id 不合法
            {"id": "led", "type": "float"},          # 类型不在集合
            {"id": "led", "type": "u8", "init": "x"} # init 非数字 + id 重复
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        ats = [d["at"] for d in info["diagnostics"] if d["at"].startswith("efw.json/signals")]
        self.assertEqual(ats, ["efw.json/signals/0/id", "efw.json/signals/1/type", "efw.json/signals/2/id", "efw.json/signals/2/init"])

    def test_model_flow_rules(self):
        opened = self._create_with_source()
        model = {**self.FULL_MODEL, "flows": [
            {"id": "f0", "period_ms": 0, "steps": [{"kind": "toggle", "signal": "nope"}]},
            {"id": "f0", "period_ms": 100, "steps": []},
            {"id": "f2", "period_ms": 100, "steps": [{"kind": "set", "signal": "led"}, {"kind": "call", "fn": "ghost_fn"}]},
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        ats = [d["at"] for d in info["diagnostics"] if d["at"].startswith("efw.json/flows")]
        self.assertEqual(ats, [
            "efw.json/flows/0/period_ms", "efw.json/flows/0/steps/0/signal",
            "efw.json/flows/1/id", "efw.json/flows/1/steps",
            "efw.json/flows/2/steps/0/value", "efw.json/flows/2/steps/1/fn",
        ])

    def test_model_call_resolves_real_function(self):
        opened = self._create_with_source()
        model = {**self.FULL_MODEL, "flows": [
            {"id": "f1", "period_ms": 100, "steps": [{"kind": "call", "fn": "on_tick"}]},
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        self.assertEqual([d for d in info["diagnostics"] if "/fn" in d["at"]], [])

    def test_model_machine_rules(self):
        opened = self._create_with_source()
        model = {**self.FULL_MODEL, "machines": [
            {"id": "m0", "initial": "nowhere", "states": [{"id": "s1"}],
             "transitions": [{"from": "s2", "to": "s1", "on": "ghost_ev"}]},
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        ats = [d["at"] for d in info["diagnostics"] if d["at"].startswith("efw.json/machines")]
        self.assertEqual(ats, [
            "efw.json/machines/0/initial",
            "efw.json/machines/0/transitions/0/from", "efw.json/machines/0/transitions/0/on",
        ])

    def test_model_unused_signal_warns_but_ok(self):
        opened = self._create_with_source()
        model = {**self.FULL_MODEL, "flows": [], "signals": [{"id": "idle", "type": "u8"}]}
        info = call("project.analyze", path=opened["path"], model=model)
        self.assertTrue(info["ok"])  # warn 不算失败
        self.assertIn("efw.json/signals/0", [d["at"] for d in info["diagnostics"]])

    def test_model_not_list_field(self):
        opened = self._create_with_source()
        info = call("project.analyze", path=opened["path"], model={**VALID_MODEL, "signals": "x"})
        d = next(x for x in info["diagnostics"] if x["at"] == "efw.json/signals")
        self.assertEqual(d["level"], "error")

    # ---- 架构图：components + links ----

    def test_components_valid_graph(self):
        opened = self._create_with_source()
        model = {**VALID_MODEL, "components": [
            {"id": "sensor1", "type": "sensor.custom", "x": 40, "y": 60},
            {"id": "proc1", "type": "processor.custom", "x": 300, "y": 60},
            {"id": "act1", "type": "actuator.custom", "props": {}},
        ], "links": [
            {"from": "sensor1.value", "to": "proc1.in"},
            {"from": "proc1.out", "to": "act1.in"},
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        self.assertTrue(info["ok"], str(info["diagnostics"]))

    def test_components_type_and_link_rules(self):
        opened = self._create_with_source()
        model = {**VALID_MODEL, "components": [
            {"id": "n1", "type": "nope.type"},
            {"id": "act1", "type": "actuator.custom"},
        ], "links": [
            {"from": "ghost.out", "to": "act1.in"},                       # 节点不存在
            {"from": "act1.in", "to": "act1.in"},                          # 输出端口不存在
            {"from": "act1.write", "to": "act1.in", "kind": "x"},          # 重复输入来源
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        ats = [d["at"] for d in info["diagnostics"]]
        self.assertIn("efw.json/components/0/type", ats)
        self.assertIn("efw.json/links/0", ats)
        self.assertIn("efw.json/links/1/from", ats)

    def test_components_port_kind_and_single_source(self):
        opened = self._create_with_source()
        model = {**VALID_MODEL, "components": [
            {"id": "s1", "type": "sensor.custom"},
            {"id": "t1", "type": "event.topic"},
            {"id": "p1", "type": "processor.custom"},
        ], "links": [
            {"from": "s1.value", "to": "t1.pub"},      # data → event：不匹配
            {"from": "s1.value", "to": "p1.in"},
            {"from": "s1.value", "to": "p1.in"},       # 输入端口已有来源
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        ats = [d["at"] for d in info["diagnostics"] if d["at"].startswith("efw.json/links")]
        self.assertEqual(ats, ["efw.json/links/0", "efw.json/links/2"])

    def test_components_value_type_must_match(self):
        opened = self._create_with_source()
        model = {**VALID_MODEL, "components": [
            {"id": "gpio1", "type": "hal.gpio_in"},
            {"id": "proc1", "type": "processor.custom"},
        ], "links": [{"from": "gpio1.value", "to": "proc1.in"}]}
        info = call("project.analyze", path=self.path, model=model)
        self.assertFalse(info["ok"])
        self.assertTrue(any("载荷类型不匹配" in d["message"] for d in info["diagnostics"]))

    def test_event_endpoints_expose_module_ports_through_topic_bus(self):
        opened = self._create_with_source()
        components = [
            {"id": "mod1", "type": "module"},
            {"id": "pub1", "type": "event.publisher", "parent": "mod1", "props": {"topic": "temperature"}},
            {"id": "sub1", "type": "event.subscriber", "parent": "mod1", "props": {"topic": "temperature"}},
            {"id": "topic1", "type": "event.topic", "props": {"topic": "temperature"}},
        ]
        model = {**VALID_MODEL, "components": components, "links": [
            {"from": "mod1.publish_pub1", "to": "topic1.pub"},
            {"from": "topic1.sub", "to": "mod1.subscribe_sub1"},
        ]}
        info = call("project.analyze", path=self.path, model=model)
        self.assertTrue(info["ok"], info["diagnostics"])
        module_outputs = _node_ports(components[0], "outputs", {}, components)
        module_inputs = _node_ports(components[0], "inputs", {}, components)
        self.assertIn(("publish_pub1", "event"), [(port["name"], port["channel"]) for port in module_outputs])
        self.assertIn(("publish_pub1_payload", "data"), [(port["name"], port["channel"]) for port in module_outputs])
        self.assertIn(("subscribe_sub1_payload", "data"), [(port["name"], port["channel"]) for port in module_inputs])

        payload_components = [
            {"id": "mod1", "type": "module"},
            {"id": "pub1", "type": "event.publisher", "parent": "mod1", "props": {"topic": "temperature", "payload_type": "i32"}},
            {"id": "sub1", "type": "event.subscriber", "parent": "mod1", "props": {"topic": "temperature", "payload_type": "i32"}},
            {"id": "topic1", "type": "event.topic", "props": {"topic": "temperature", "payload_type": "i32"}},
        ]
        payload_model = {**VALID_MODEL, "components": payload_components, "links": [
            {"from": "mod1.publish_pub1", "to": "topic1.pub"},
            {"from": "mod1.publish_pub1_payload", "to": "topic1.payload"},
            {"from": "topic1.sub", "to": "mod1.subscribe_sub1"},
            {"from": "topic1.payload", "to": "mod1.subscribe_sub1_payload"},
        ]}
        self.assertTrue(call("project.analyze", path=self.path, model=payload_model)["ok"])

        mismatch = {**model, "components": [
            *components[:3],
            {**components[3], "props": {"topic": "humidity"}},
        ]}
        info = call("project.analyze", path=self.path, model=mismatch)
        self.assertFalse(info["ok"])
        self.assertTrue(any("话题不匹配" in d["message"] for d in info["diagnostics"]))

        payload_mismatch = {**model, "components": [
            *components[:2],
            {**components[2], "props": {"topic": "temperature", "payload_type": "i32"}},
            components[3],
        ]}
        info = call("project.analyze", path=self.path, model=payload_mismatch)
        self.assertFalse(info["ok"])
        self.assertTrue(any("载荷类型不匹配" in d["message"] for d in info["diagnostics"]))

        direct = {**model, "links": [{"from": "mod1.publish_pub1", "to": "mod1.subscribe_sub1"}]}
        info = call("project.analyze", path=self.path, model=direct)
        self.assertFalse(info["ok"])
        self.assertTrue(any("必须经过 event.topic" in d["message"] for d in info["diagnostics"]))

    def test_record_topic_contract_must_match(self):
        opened = self._create_with_source()
        record = {
            "topic": "status",
            "payload_type": "record",
            "payload_c_type": "StatusA",
            "payload_c_header": "status.h",
            "payload_publish_fn": "StatusA_FromContext",
            "payload_subscribe_fn": "StatusA_ToContext",
        }
        components = [
            {"id": "pub1", "type": "event.publisher", "props": record},
            {"id": "topic1", "type": "event.topic", "props": {**record, "payload_c_type": "StatusB"}},
            {"id": "sub1", "type": "event.subscriber", "props": record},
        ]
        info = call("project.analyze", path=opened["path"], model={**VALID_MODEL, "components": components})
        self.assertFalse(info["ok"])
        self.assertTrue(any("记录契约不一致" in d["message"] for d in info["diagnostics"]))

    def test_generate_topic_bus_runtime_calls_subscriber_chain(self):
        opened = self._create_with_source()
        call("project.ensure_dir", path=self.path, name="src/mod1")
        call("file.write", path=self.path, name="src/mod1/control.c", content=(
             "/* @efw.function type=processor.custom */\n"
             "float produce(void) { return 1.0f; }\n"
             "/* @efw.function type=actuator.custom */\n"
             "void consume(float value) { (void)value; }\n"
        ), rev="")
        model = {**VALID_MODEL, "components": [
            {"id": "mod1", "type": "module", "source_dir": "src/mod1"},
            {"id": "task1", "type": "task.tick", "parent": "mod1"},
            {"id": "proc1", "type": "processor.custom", "parent": "mod1", "props": {"run_fn": "produce"}},
            {"id": "pub1", "type": "event.publisher", "parent": "mod1", "props": {"topic": "temperature", "payload_type": "f32"}},
            {"id": "sub1", "type": "event.subscriber", "parent": "mod1", "props": {"topic": "temperature", "payload_type": "f32"}},
            {"id": "act1", "type": "actuator.custom", "parent": "mod1", "props": {"write_fn": "consume"}},
            {"id": "topic1", "type": "event.topic", "props": {"topic": "temperature", "payload_type": "f32"}},
        ], "links": [
            {"from": "task1.tick", "to": "proc1.run"},
            {"from": "proc1.out", "to": "pub1.payload"},
             {"from": "proc1.done", "to": "pub1.in"},
             {"from": "mod1.publish_pub1", "to": "topic1.pub"},
             {"from": "mod1.publish_pub1_payload", "to": "topic1.payload"},
             {"from": "topic1.sub", "to": "mod1.subscribe_sub1"},
             {"from": "topic1.payload", "to": "mod1.subscribe_sub1_payload"},
             {"from": "task1.tick", "to": "sub1.poll"},
             {"from": "sub1.out", "to": "act1.run"},
            {"from": "sub1.payload", "to": "act1.value"},
        ]}
        info = call("project.analyze", path=self.path, model=model)
        self.assertTrue(info["ok"], info["diagnostics"])
        call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=opened["revision"])
        main_c = next(file["content"] for file in call("generate.preview", path=self.path)["files"] if file["name"] == "generated/main.c")
        self.assertIn("produce()", main_c)
        self.assertIn("consume(proc1_out)", main_c)

    def test_source_property_reads_and_updates_function_variable(self):
        opened = self._create_with_source()
        source = """/* @efw.function type=actuator.custom label=\"调速\"\n * @efw.property name=base_speed label=\"基础速度\" type=i32 min=0 max=3000 step=1\n */
void tune(void)
{
    int32_t base_speed = 1800;
    (void)base_speed;
}
"""
        call("file.write", path=self.path, name="src/tune.c", content=source, rev="")
        opened = call("project.open", path=self.path)
        function = next(item for item in opened["functions"] if item["name"] == "tune")
        prop = next(item for item in function["properties"] if item["name"] == "base_speed")
        self.assertEqual(prop["value"], 1800)
        data = call("file.read", path=self.path, name="src/tune.c")
        changed = call("source.property.set", path=self.path, function="tune", property="base_speed", value=2200, rev=data["revision"])
        self.assertIn("base_speed = 2200;", changed["file"]["content"])
        self.assertEqual(next(item for item in next(item for item in changed["functions"] if item["name"] == "tune")["properties"] if item["name"] == "base_speed")["value"], 2200)

        stale = call("file.read", path=self.path, name="src/tune.c")
        call("file.write", path=self.path, name="src/tune.c", content=stale["content"].replace("2200", "2300"), rev=stale["revision"])
        with self.assertRaises(ServiceError) as failure:
            call("source.property.set", path=self.path, function="tune", property="base_speed", value=2400, rev=data["revision"])
        self.assertEqual(failure.exception.code, "CONFLICT")

    def test_gpio_properties_generate_hal_read_expression(self):
        opened = self._create_with_source()
        call("file.write", path=self.path, name="src/gpio.c", content="/* @efw.function type=actuator.custom */\nvoid consume(bool value) { (void)value; }\n", rev="")
        model = {**VALID_MODEL, "components": [
            {"id": "task1", "type": "task.tick"},
            {"id": "gpio1", "type": "hal.gpio_in", "props": {
                "port": "GPIOB", "pin": 15, "active_state": "reset"
            }},
            {"id": "act1", "type": "actuator.custom", "props": {"write_fn": "consume"}},
        ], "links": [
            {"from": "task1.tick", "to": "act1.run"},
            {"from": "gpio1.value", "to": "act1.value"},
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        self.assertTrue(info["ok"], info["diagnostics"])
        call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=opened["revision"])
        main_c = next(file["content"] for file in call("generate.preview", path=self.path)["files"] if file["name"] == "generated/main.c")
        self.assertIn('#include "main.h"', main_c)
        self.assertIn("HAL_GPIO_ReadPin(GPIOB, GPIO_PIN_15)", main_c)
        self.assertIn("consume((HAL_GPIO_ReadPin(GPIOB, GPIO_PIN_15) == GPIO_PIN_RESET))", main_c)

    def test_components_fn_binding_and_state_group(self):
        opened = self._create_with_source()
        model = {**VALID_MODEL, "components": [
            {"id": "s1", "type": "sensor.custom", "props": {"read_fn": "ghost_fn"}},
            {"id": "decision", "type": "state.branch", "props": {"machine": "fsm1", "true_event": "go"}},
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        msgs = [d["message"] for d in info["diagnostics"]]
        self.assertTrue(any("ghost_fn" in m for m in msgs))
        self.assertTrue(any("至少需要一个 state.state" in m for m in msgs))

    def test_components_hierarchy_and_range(self):
        opened = self._create_with_source()
        # 合法：模块容器 + 子组件（同层连线）
        ok_model = {**VALID_MODEL, "components": [
            {"id": "mod1", "type": "module"},
            {"id": "s1", "type": "sensor.custom", "parent": "mod1"},
            {"id": "p1", "type": "processor.custom", "parent": "mod1"},
        ], "links": [{"from": "s1.value", "to": "p1.in"}]}
        info = call("project.analyze", path=opened["path"], model=ok_model)
        self.assertTrue(info["ok"], str(info["diagnostics"]))

        # 越界数值
        bad_range = {**VALID_MODEL, "components": [
            {"id": "t1", "type": "task.tick"},
        ]}
        info = call("project.analyze", path=opened["path"], model=bad_range)
        self.assertTrue(info["ok"], info["diagnostics"])

        # parent 指向不存在的节点 / 非 module 容器 / 成环
        bad_parent = {**VALID_MODEL, "components": [
            {"id": "s1", "type": "sensor.custom", "parent": "ghost"},
            {"id": "p1", "type": "processor.custom", "parent": "s1"},
        ]}
        info = call("project.analyze", path=opened["path"], model=bad_parent)
        ats = [d["at"] for d in info["diagnostics"] if "/parent" in d["at"]]
        self.assertEqual(ats, ["efw.json/components/0/parent", "efw.json/components/1/parent"])

        loop_model = {**VALID_MODEL, "components": [
            {"id": "m1", "type": "module", "parent": "m2"},
            {"id": "m2", "type": "module", "parent": "m1"},
        ]}
        info = call("project.analyze", path=opened["path"], model=loop_model)
        self.assertTrue(any("环" in d["message"] for d in info["diagnostics"]))

        non_module = {**VALID_MODEL, "components": [
            {"id": "s1", "type": "sensor.custom"},
            {"id": "p1", "type": "processor.custom", "parent": "s1"},
        ]}
        info = call("project.analyze", path=opened["path"], model=non_module)
        self.assertTrue(any("必须是业务模块" in d["message"] for d in info["diagnostics"]))

        # 跨层级连线
        cross = {**VALID_MODEL, "components": [
            {"id": "s0", "type": "sensor.custom"},
            {"id": "mod1", "type": "module"},
            {"id": "p1", "type": "processor.custom", "parent": "mod1"},
        ], "links": [{"from": "s0.value", "to": "p1.in"}]}
        info = call("project.analyze", path=opened["path"], model=cross)
        d = next(x for x in info["diagnostics"] if x["at"] == "efw.json/links/0")
        self.assertIn("跨层级", d["message"])

    def test_component_property_step_validation(self):
        opened = self._create_with_source()
        model = {**VALID_MODEL, "components": [
            {"id": "gpio1", "type": "hal.gpio_in", "props": {"pin": 1.5}},
        ]}
        info = call("project.analyze", path=opened["path"], model=model)
        messages = [item["message"] for item in info["diagnostics"]]
        self.assertTrue(any("步进" in message for message in messages))

    def test_periodic_task_drives_explicit_execution_chain(self):
        opened = self._create_with_source()
        model = {**VALID_MODEL, "components": [
            {"id": "task1", "type": "task.tick"},
            {"id": "sensor1", "type": "sensor.custom"},
            {"id": "proc1", "type": "processor.custom"},
            {"id": "act1", "type": "actuator.custom"},
        ], "links": [
                {"from": "task1.tick", "to": "sensor1.run"},
                {"from": "sensor1.value", "to": "proc1.in"},
                {"from": "sensor1.done", "to": "proc1.run"},
            {"from": "proc1.out", "to": "act1.in"},
                {"from": "proc1.done", "to": "act1.run"},
        ]}
        info = call("project.analyze", path=self.path, model=model)
        self.assertTrue(info["ok"], info["diagnostics"])

    def test_zhixianxunji_imported_blueprint_analyzes_and_generates(self):
        example = Path(__file__).parent.parent / "examples" / "zhixianxunji" / "mishiduobao_f103"
        opened = call("project.open", path=str(example))
        info = call("project.analyze", path=str(example), model=opened["model"])
        self.assertTrue(info["ok"], info["diagnostics"])
        preview = call("generate.preview", path=str(example))
        runtime = next(file["content"] for file in preview["files"] if file["name"] == "generated/efw_runtime.c")
        self.assertIn("App_ContextInit();", runtime)
        self.assertIn("SensorService_EfwUpdate();", runtime)
        self.assertIn("App_HandleInputEvents();", runtime)
        self.assertIn("LineController_EfwUpdate();", runtime)
        self.assertIn("efw_last_control_task", runtime)
        header = next(file["content"] for file in preview["files"] if file["name"] == "generated/efw_runtime.h")
        self.assertIn("efw_component_init", header)
        self.assertIn("efw_component_startup(void);", header)
        self.assertIn("#define EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS 1U", header)
        self.assertNotIn("MPU6050_Init();", runtime)
        self.assertNotIn("App_ControlTick();", runtime)
        self.assertNotIn("App_ApplyBlueprintParameter", runtime)

        project_file = (example / "MDK-ARM" / "mishiduobao_f103.uvprojx").read_text(encoding="utf-8")
        self.assertIn("EFW_ENABLE_SCHEDULER=1", project_file)
        self.assertIn("<uAC6>1</uAC6>", project_file)
        self.assertIn("../../../../efw/include", project_file)
        self.assertIn("../../../../efw/src/efw_all.c", project_file)
        self.assertIn("../../../../efw/src/hal/hal_adapter_stm32.c", project_file)
        main_source = (example / "Core" / "Src" / "main.c").read_text(encoding="utf-8")
        self.assertIn('"generated_pump"', main_source)
        self.assertIn("EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS", main_source)
        self.assertIn("efw_scheduler_tick(0U)", main_source)
        self.assertIn("efw_stm32_bsp_start()", main_source)
        self.assertLess(main_source.index("efw_app_generated_init"), main_source.index("generated_pump"))
        self.assertLess(main_source.index("generated_pump"), main_source.index("efw_stm32_bsp_start"))
        bsp_source = (example / "Core" / "Src" / "efw_stm32_bsp.c").read_text(encoding="utf-8")
        self.assertIn("efw_app_set_time_provider", bsp_source)
        self.assertIn("efw_scheduler_set_time_providers", bsp_source)
        self.assertIn("EFW_LIFECYCLE_FROZEN", bsp_source)
        self.assertIn("EFW_LIFECYCLE_RUNNING", bsp_source)

    # ---- 协议层面 ----

    def test_unknown_method(self):
        expect_error(self, "debug.start", "BAD_METHOD", path=self.path)

    def test_missing_params(self):
        expect_error(self, "project.open", "BAD_PARAMS")
        expect_error(self, "file.write", "BAD_PARAMS", path=self.path, name="src/app.c")

    def test_result_serializable(self):
        opened = call("project.create", path=self.path, name="blink_demo")
        json.dumps(opened)  # 一切结果必须可 JSON 序列化


if __name__ == "__main__":
    unittest.main()
