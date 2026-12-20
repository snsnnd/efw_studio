"""服务层 unittest：直接调 dispatch，不起进程（真实 stdio 往返见 tests/bridge.test.mjs）。

M5 最终切换后只覆盖现役接口：项目生命周期、文件 revision、模板、搜索、索引卡片、
v1 拒绝与 v2 检查/连线校验。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.fsutil import ServiceError
from efw_studio.service import dispatch, wait_for_index

VALID_MODEL = {
    "version": 2,
    "name": "blink_demo",
    "tick_ms": 1,
    "platform": {"kind": "host", "profile": "host_default"},
    "components": [],
    "links": [],
}

TEMPLATE_C = """#include "app.h"

/* EFW USER BEGIN on_tick */
void on_tick(void) {
    /* user code */
}
/* EFW USER END on_tick */
"""

V2_MODEL = {
    "version": 2,
    "name": "switch_v2",
    "tick_ms": 1,
    "platform": {"kind": "host", "profile": "host_default"},
    "components": [
        {"id": "m", "type": "module", "source_dir": "src"},
        {"id": "tick", "type": "task.tick", "parent": "m"},
        {
            "id": "act",
            "type": "system.action",
            "parent": "m",
            "bindings": {"run": {"function": "act_run", "args": [], "returns": {"kind": "void"}}},
        },
        {"id": "pub", "type": "event.publisher", "parent": "m", "props": {"topic_ref": "bus"}},
        {"id": "bus", "type": "event.topic", "props": {"name": "bus", "mode": "latest", "payload_type": "void"}},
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
            "id": "tick_pub",
            "kind": "connection",
            "channel": "event",
            "from": {"node": "tick", "port": "tick"},
            "to": {"node": "pub", "port": "run"},
        },
    ],
}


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
        (self.root / "Makefile").write_text("all:\n\t@:\n", encoding="utf-8", newline="\n")
        (self.root / "Drivers" / "STM32G4xx_HAL_Driver").mkdir(parents=True)
        (self.root / "Core" / "Src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8", newline="\n")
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
        from efw_studio.platform.importers import Stm32ImporterProvider
        inspection = Stm32ImporterProvider().inspect(self.root)
        self.assertEqual(dict(inspection.model), opened["model"])
        self.assertEqual(opened["platform"]["kind"], "stm32")
        self.assertEqual(opened["platform"]["device"], "STM32G431R(6-8-B)Tx")
        self.assertEqual(opened["platform"]["profile"], "stm32g431rbtx")
        self.assertTrue(opened["platform"]["external_project"])
        self.assertEqual(opened["platform"]["project_dir"], ".")
        self.assertEqual(opened["model"]["build"]["backend"], "g431_gnu_make")
        self.assertEqual(opened["platform"]["keil_project"], "MDK-ARM/aaa.uvprojx")
        self.assertIn("Core/Src/main.c", opened["files"])
        self.assertIn("Core/Inc/main.h", opened["files"])
        self.assertIn("bsp/sensor.c", opened["files"])
        self.assertNotIn("Drivers/STM32G4xx_HAL_Driver", opened["platform"]["scan_roots"])
        self.assertTrue(any(fn["name"] == "read_sensor" and fn["file"] == "bsp/sensor.c" for fn in opened["functions"]))
        self.assertEqual(call("file.read", path=self.path, name="Core/Src/main.c")["content"], "int main(void) { return 0; }\n")
        self.assertTrue((self.root / "efw.json").is_file())

        expect_error(self, "project.import", "CONFLICT", path=self.path)

    def test_open_missing_project(self):
        expect_error(self, "project.open", "NOT_FOUND", path=self.path)

    def test_open_rejects_non_object_manifest(self):
        self.root.mkdir(parents=True)
        (self.root / "efw.json").write_text("[]", encoding="utf-8")
        expect_error(self, "project.open", "BAD_MODEL", path=self.path)

    def test_open_lists_sources_sorted_and_ignores_dotfiles(self):
        call("project.create", path=self.path, name="blink_demo")
        for name, content in (
            ("src/b.c", "int b;\n"),
            ("src/a.c", "int a;\n"),
            ("src/.hidden.c", "int hidden;\n"),
            ("board/io.h", "void io(void);\n"),
        ):
            call("file.write", path=self.path, name=name, content=content, rev="")
        opened = call("project.open", path=self.path)
        self.assertEqual(opened["files"], ["board/io.h", "src/a.c", "src/b.c"])
        self.assertIn("src", opened["directories"])
        self.assertIn("board", opened["directories"])

    def test_open_parses_function_cards_from_implementations(self):
        call("project.create", path=self.path, name="blink_demo")
        call(
            "file.write",
            path=self.path,
            name="src/app.c",
            content='/* @efw.function type=sensor.custom label="采样" */\nfloat read_value(int raw) {\n    return (float)raw;\n}\n',
            rev="",
        )
        opened = call("project.open", path=self.path)
        card = next(item for item in opened["functions"] if item["name"] == "read_value")
        self.assertEqual(card["return_type"], "float")
        self.assertEqual(card["file"], "src/app.c")
        self.assertEqual(card["params"][0]["name"], "raw")

    # ---- file.read / file.write ----

    def test_read_file(self):
        call("project.create", path=self.path, name="blink_demo")
        call("file.write", path=self.path, name="src/app.c", content=TEMPLATE_C, rev="")
        data = call("file.read", path=self.path, name="src/app.c")
        self.assertEqual(data["content"], TEMPLATE_C)
        self.assertEqual(len(data["revision"]), 12)

    def test_write_new_file_then_update(self):
        call("project.create", path=self.path, name="blink_demo")
        first = call("file.write", path=self.path, name="src/app.c", content=TEMPLATE_C, rev="")
        second = call("file.write", path=self.path, name="src/app.c", content=TEMPLATE_C + "\n", rev=first["revision"])
        self.assertNotEqual(first["revision"], second["revision"])

    def test_write_conflict_on_stale_revision(self):
        call("project.create", path=self.path, name="blink_demo")
        first = call("file.write", path=self.path, name="src/app.c", content=TEMPLATE_C, rev="")
        expect_error(self, "file.write", "CONFLICT", path=self.path, name="src/app.c", content="x", rev=first["revision"] + "0")

    def test_write_conflict_when_target_exists_but_rev_empty(self):
        call("project.create", path=self.path, name="blink_demo")
        call("file.write", path=self.path, name="src/app.c", content=TEMPLATE_C, rev="")
        expect_error(self, "file.write", "CONFLICT", path=self.path, name="src/app.c", content="x", rev="")

    def test_write_efw_json_valid_updates_project(self):
        created = call("project.create", path=self.path, name="blink_demo")
        model = {**VALID_MODEL, "tick_ms": 2}
        written = call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=created["revision"])
        self.assertEqual(json.loads(written["content"]), model)
        self.assertEqual(call("project.open", path=self.path)["model"], model)

    def test_write_rejects_out_of_scope_names(self):
        call("project.create", path=self.path, name="blink_demo")
        for name in ("../escape.c", "/abs.c", "src/../escape.c", "generated/main.c", "docs/a.c"):
            with self.assertRaises(ServiceError) as ctx:
                dispatch("file.write", {"path": self.path, "name": name, "content": "x", "rev": ""})
            self.assertIn(ctx.exception.code, ("BAD_NAME", "BAD_PATH"))

    def test_template_ok_and_unpaired(self):
        call("project.create", path=self.path, name="blink_demo")
        call("file.write", path=self.path, name="src/app.c", content=TEMPLATE_C, rev="")
        broken = TEMPLATE_C.replace("/* EFW USER END on_tick */", "")
        expect_error(self, "file.write", "TEMPLATE", path=self.path, name="src/app.c", content=broken, rev="")

    # ---- search ----

    def test_search_literal_case_and_efw_json(self):
        call("project.create", path=self.path, name="blink_demo")
        call("file.write", path=self.path, name="src/app.c", content="int Led_On;\nint led_on;\n", rev="")
        fold = call("project.search", path=self.path, query="led_on")
        self.assertEqual(fold["total"], 2)
        exact = call("project.search", path=self.path, query="Led_On", case_sensitive=True)
        self.assertEqual(exact["total"], 1)
        manifest = call("project.search", path=self.path, query="blink_demo")
        self.assertTrue(any(item["name"] == "efw.json" for item in manifest["files"]))

    def test_search_regex_and_errors(self):
        call("project.create", path=self.path, name="blink_demo")
        call("file.write", path=self.path, name="src/app.c", content="int a1;\nint a2;\n", rev="")
        result = call("project.search", path=self.path, query=r"a\d", regex=True)
        self.assertEqual(result["total"], 2)
        expect_error(self, "project.search", "BAD_PARAMS", path=self.path, query="(", regex=True)

    # ---- v1 拒绝 ----

    def test_v1_project_is_unsupported(self):
        call("project.create", path=self.path, name="blink_demo")
        created = call("project.open", path=self.path)
        model = {
            "version": 1,
            "name": "blink_demo",
            "tick_ms": 1,
            "platform": {"kind": "host"},
            "components": [
                {"id": "m", "type": "module", "source_dir": "src"},
                {"id": "tick", "type": "task.tick", "parent": "m"},
            ],
            "links": [],
        }
        call("file.write", path=self.path, name="efw.json", content=json.dumps(model), rev=created["revision"])
        expect_error(self, "project.open", "UNSUPPORTED", path=self.path)
        expect_error(self, "blueprint.check", "UNSUPPORTED", path=self.path)

    def test_v2_connection_check_and_save(self):
        call("project.create", path=self.path, name="blink_demo")
        created = call("project.open", path=self.path)
        call("file.write", path=self.path, name="efw.json", content=json.dumps(V2_MODEL), rev=created["revision"])
        valid = call(
            "blueprint.connection.check",
            path=self.path,
            from_node="tick",
            from_port="tick",
            to_node="act",
            to_port="run",
        )
        self.assertTrue(valid["ok"], valid["diagnostics"])
        self.assertEqual(valid["channel"], "event")
        duplicate = call(
            "blueprint.connection.check",
            path=self.path,
            from_node="tick",
            from_port="tick",
            to_node="pub",
            to_port="run",
            model=V2_MODEL,
        )
        self.assertFalse(duplicate["ok"], duplicate["diagnostics"])
        self.assertTrue(any(item["code"] == "EFW0302" for item in duplicate["diagnostics"]))

    # ---- dispatch 边界 ----

    def test_unknown_method(self):
        expect_error(self, "debug.start", "BAD_METHOD")

    def test_missing_params(self):
        expect_error(self, "project.open", "BAD_PARAMS")

    def test_result_serializable(self):
        call("project.create", path=self.path, name="blink_demo")
        json.dumps(call("project.open", path=self.path), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
