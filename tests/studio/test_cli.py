"""CLI 命令式命令的端到端用例（临时目录内执行）。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from efw_studio.studio import cli, keil

REPO = Path(__file__).resolve().parents[2]


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory(dir=REPO)
        self.root = Path(self._tmp.name)
        os.chdir(self.root)

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def new_project(self) -> None:
        code, _, _ = self.run_cli(
            "new", "--name", "demo", "--target", "stm32f103c8",
            "--core", "cortex-m3", "--flash", "64", "--ram", "20",
        )
        self.assertEqual(code, 0)

    def project(self) -> dict:
        return json.loads((self.root / "efw.project.json").read_text(encoding="utf-8"))

    def snapshot(self) -> str:
        return (self.root / "efw.project.json").read_text(encoding="utf-8")


class NewTest(CliCase):
    def test_new_creates_project_and_main(self) -> None:
        code, out, _ = self.run_cli(
            "new", "--name", "demo", "--target", "stm32f103c8",
            "--core", "cortex-m3", "--flash", "64", "--ram", "20",
        )
        self.assertEqual(code, 0)
        self.assertIn("已创建工程 demo", out)
        data = self.project()
        self.assertEqual(data["schema"], 1)
        self.assertEqual(data["name"], "demo")
        self.assertEqual(data["target"]["mcu"], "stm32f103c8")
        self.assertEqual(data["target"]["flash_kb"], 64)
        self.assertTrue((self.root / "Core" / "Src" / "main.c").is_file())
        self.assertTrue((self.root / "generated").is_dir())

    def test_new_in_place_skips_sources(self) -> None:
        code, _, _ = self.run_cli(
            "new", "--name", "demo", "--target", "stm32f103c8", "--in-place"
        )
        self.assertEqual(code, 0)
        self.assertFalse((self.root / "Core" / "Src" / "main.c").exists())

    def test_in_place_gen_never_creates_main(self) -> None:
        code, _, _ = self.run_cli(
            "new", "--name", "demo", "--target", "stm32f103c8", "--in-place"
        )
        self.assertEqual(code, 0)
        self.assertTrue(self.project()["in_place"])
        self.assertEqual(self.run_cli("gen")[0], 0)
        self.assertFalse((self.root / "Core" / "Src" / "main.c").exists())
        self.assertTrue((self.root / "generated" / "efw_generated.c").is_file())

    def test_new_rejects_cortex_m0(self) -> None:
        code, out, _ = self.run_cli(
            "new", "--name", "demo", "--target", "stm32f103c8", "--core", "cortex-m0"
        )
        self.assertEqual(code, 1)
        self.assertIn("TARGET_UNSUPPORTED", out)
        self.assertFalse((self.root / "efw.project.json").exists())

    def test_new_twice_fails(self) -> None:
        self.new_project()
        before = self.snapshot()
        code, out, _ = self.run_cli("new", "--name", "demo2", "--target", "stm32f103c8")
        self.assertEqual(code, 1)
        self.assertIn("已存在", out)
        self.assertEqual(self.snapshot(), before)

    def test_new_rejects_app_outside_project(self) -> None:
        code, out, _ = self.run_cli(
            "new", "--name", "demo", "--target", "stm32f103c8", "--app", "../escape_app_probe.c"
        )
        self.assertEqual(code, 2)
        self.assertIn("PATH_INVALID", out)
        self.assertFalse((self.root.parent / "escape_app_probe.c").exists())
        self.assertFalse((self.root / "efw.project.json").exists())

    def test_missing_required_argument_is_usage_error(self) -> None:
        code, out, _ = self.run_cli("add", "--type", "sensor.line_tracking")
        self.assertEqual(code, 2)
        self.assertIn("BAD_USAGE", out)


class EditTest(CliCase):
    def setUp(self) -> None:
        super().setUp()
        self.new_project()

    def test_add_uses_catalog_defaults(self) -> None:
        code, out, _ = self.run_cli("add", "--type", "sensor.line_tracking", "--id", "line1")
        self.assertEqual(code, 0)
        self.assertIn("已添加 sensor.line_tracking", out)
        item = self.project()["components"][0]
        self.assertEqual(item["id"], "line1")
        self.assertEqual(item["params"], {"channel_count": 8})
        self.assertEqual(item["io"], {})
        self.assertEqual(item["impl"], {"file": "Core/Src/line1_impl.c"})

    def test_add_duplicate_and_if_not_exists(self) -> None:
        self.assertEqual(self.run_cli("add", "--type", "hal.adc", "--id", "adc1")[0], 0)
        before = self.snapshot()
        code, out, _ = self.run_cli("add", "--type", "hal.adc", "--id", "adc1")
        self.assertEqual(code, 1)
        self.assertIn("DUPLICATE_ID", out)
        self.assertEqual(self.snapshot(), before)

        code, out, _ = self.run_cli(
            "add", "--type", "hal.adc", "--id", "adc1", "--if-not-exists"
        )
        self.assertEqual(code, 0)
        self.assertIn("已存在", out)
        self.assertEqual(self.snapshot(), before)

    def test_bind_unknown_io_leaves_project_unchanged(self) -> None:
        self.run_cli("add", "--type", "sensor.line_tracking", "--id", "line1")
        before = self.snapshot()
        code, out, _ = self.run_cli("bind", "--id", "line1", "--main", "hal:nope")
        self.assertEqual(code, 1)
        self.assertIn("UNKNOWN_IO", out)
        self.assertEqual(self.snapshot(), before)

    def test_bind_then_set_param(self) -> None:
        self.run_cli("add", "--type", "hal.adc", "--id", "adc1")
        self.run_cli("add", "--type", "sensor.line_tracking", "--id", "line1")
        code, _, _ = self.run_cli("bind", "--id", "line1", "--main", "hal:adc1")
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli("set", "--id", "line1", "--param", "channel_count=4")
        self.assertEqual(code, 0)
        item = self.project()["components"][1]
        self.assertEqual(item["io"], {"main": "hal:adc1"})
        self.assertEqual(item["params"]["channel_count"], 4)

    def test_set_config_param_is_scope_mismatch(self) -> None:
        self.run_cli("add", "--type", "sensor.line_tracking", "--id", "line1")
        before = self.snapshot()
        code, out, _ = self.run_cli("set", "--id", "line1", "--param", "channels=8")
        self.assertEqual(code, 1)
        self.assertIn("SCOPE_MISMATCH", out)
        self.assertEqual(self.snapshot(), before)

    def test_set_param_type_error(self) -> None:
        self.run_cli("add", "--type", "sensor.line_tracking", "--id", "line1")
        code, out, _ = self.run_cli("set", "--id", "line1", "--param", "channel_count=abc")
        self.assertEqual(code, 1)
        self.assertIn("PARAM_TYPE", out)

    def test_disable_required_module_is_rejected(self) -> None:
        self.run_cli("add", "--type", "hal.adc", "--id", "adc1")
        before = self.snapshot()
        code, out, _ = self.run_cli("set", "--module", "hal=0")
        self.assertEqual(code, 1)
        self.assertIn("MODULE_DISABLED", out)
        self.assertEqual(self.snapshot(), before)

    def test_rm_referenced_component_is_rejected(self) -> None:
        self.run_cli("add", "--type", "hal.adc", "--id", "adc1")
        self.run_cli("add", "--type", "sensor.line_tracking", "--id", "line1")
        self.run_cli("bind", "--id", "line1", "--main", "hal:adc1")
        before = self.snapshot()
        code, out, _ = self.run_cli("rm", "--id", "adc1")
        self.assertEqual(code, 1)
        self.assertIn("UNKNOWN_COMPONENT", out)
        self.assertEqual(self.snapshot(), before)

    def test_add_reports_resource_conflict(self) -> None:
        self.assertEqual(self.run_cli("add", "--type", "hal.uart", "--id", "uart1")[0], 0)
        code, _, err = self.run_cli("add", "--type", "hal.uart", "--id", "uart2")
        self.assertEqual(code, 0)
        self.assertIn("RESOURCE_CONFLICT", err)
        self.assertEqual(
            [item["id"] for item in self.project()["components"]], ["uart1", "uart2"]
        )

        code, out, _ = self.run_cli("add", "--type", "hal.uart", "--id", "uart3", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["warnings"][0]["code"], "RESOURCE_CONFLICT")

    def test_rm_component(self) -> None:
        self.run_cli("add", "--type", "hal.adc", "--id", "adc1")
        code, _, _ = self.run_cli("rm", "--id", "adc1")
        self.assertEqual(code, 0)
        self.assertEqual(self.project()["components"], [])

    def test_ls_and_show(self) -> None:
        self.run_cli("add", "--type", "sensor.line_tracking", "--id", "line1")
        code, out, _ = self.run_cli("ls", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["components"][0]["id"], "line1")

        code, out, _ = self.run_cli("show", "--id", "line1")
        self.assertEqual(code, 0)
        shown = json.loads(out)
        self.assertEqual(shown["params"]["channel_count"], 8)

    def test_json_error_shape(self) -> None:
        code, out, _ = self.run_cli("rm", "--id", "ghost", "--json")
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "UNKNOWN_COMPONENT")
        self.assertIn("path", payload["errors"][0])

    def test_check_json_carries_warnings(self) -> None:
        self.run_cli("add", "--type", "hal.adc", "--id", "adc1")
        self.assertEqual(self.run_cli("gen")[0], 0)
        code, out, _ = self.run_cli("check", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["warnings"])
        self.assertEqual(payload["warnings"][0]["code"], "PARAM_IS_DEFAULT")

    def test_patch_is_atomic(self) -> None:
        ops = [
            {"op": "add", "component": {"id": "adc1", "type": "hal.adc"}},
            {"op": "add", "component": {"id": "line1", "type": "sensor.line_tracking"}},
            {"op": "bind", "id": "line1", "io": {"main": "hal:adc1"}},
        ]
        path = self.root / "ops.json"
        path.write_text(json.dumps(ops), encoding="utf-8")
        code, _, _ = self.run_cli("patch", "--file", str(path))
        self.assertEqual(code, 0)
        self.assertEqual(len(self.project()["components"]), 2)

        before = self.snapshot()
        bad = ops + [{"op": "rm", "id": "adc1"}]
        path.write_text(json.dumps(bad), encoding="utf-8")
        code, out, _ = self.run_cli("patch", "--file", str(path))
        self.assertEqual(code, 1)
        self.assertEqual(self.snapshot(), before)

    def test_patch_rejects_malformed_ops(self) -> None:
        path = self.root / "ops.json"
        before = self.snapshot()
        for bad in (
            [{"op": "add", "component": "hal.adc"}],
            [{"op": "bind", "id": "line1", "io": {"extra": "hal:adc1"}}],
            [{"op": "set", "id": "line1", "params": ["kp=1"]}],
        ):
            path.write_text(json.dumps(bad), encoding="utf-8")
            code, out, _ = self.run_cli("patch", "--file", str(path))
            self.assertEqual(code, 2, out)
            self.assertIn("BAD_USAGE", out)
            self.assertEqual(self.snapshot(), before)


class StructureTest(CliCase):
    """坏结构必须给结构化错误，不能落到 exit 4 的 traceback。"""

    def write(self, **over) -> None:
        data = {
            "schema": 1,
            "efw": {"path": str(REPO / "efw")},
            "name": "demo",
            "target": {
                "mcu": "stm32f103c8", "core": "cortex-m3", "toolchain": "gcc",
                "flash_kb": 64, "ram_kb": 20,
            },
            "sources": {"app": "Core/Src/main.c", "generated_dir": "generated"},
            "components": [],
        }
        data.update(over)
        (self.root / "efw.project.json").write_text(json.dumps(data), encoding="utf-8")

    def test_show_rejects_non_array_components(self) -> None:
        self.write(components=5)
        code, out, err = self.run_cli("show", "--id", "line1", "--json")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)
        self.assertEqual(json.loads(out)["errors"][0]["code"], "SCHEMA_INVALID")

    def test_check_rejects_capacity_and_module_types(self) -> None:
        for name, over in (
            ("capacity", {"capacity": {"sensors": "x"}}),
            ("modules", {"modules": {"hal": "yes"}}),
        ):
            with self.subTest(name):
                self.write(**over)
                code, out, _ = self.run_cli("check", "--json")
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(out)["errors"][0]["code"], "SCHEMA_INVALID")

    def test_unsupported_schema_exits_env(self) -> None:
        self.write(schema=2)
        code, out, _ = self.run_cli("check", "--json")
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["errors"][0]["code"], "SCHEMA_VERSION")
        code, _, _ = self.run_cli("ls")
        self.assertEqual(code, 3)

    def test_help_hides_patch(self) -> None:
        code, out, _ = self.run_cli("--help")
        self.assertEqual(code, 0)
        self.assertNotIn("patch", out)
        self.assertNotIn("SUPPRESS", out)


class GenCheckTest(CliCase):
    def test_missing_generated_file_reports_actual_dir(self) -> None:
        self.new_project()
        data = self.project()
        data["sources"]["generated_dir"] = "gen2"
        (self.root / "efw.project.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.run_cli("gen")[0], 0)
        (self.root / "gen2" / "efw_generated.c").unlink()

        code, out, _ = self.run_cli("gen", "--check", "--json")
        self.assertEqual(code, 1)
        error = json.loads(out)["errors"][0]
        self.assertEqual(error["code"], "GENERATED_MODIFIED")
        self.assertEqual(error["message"], "生成物缺失：gen2/efw_generated.c")
        self.assertEqual(error["path"], "gen2/efw_generated.c")


class BuildTest(CliCase):
    def test_build_blocks_on_invalid_project_before_writing(self) -> None:
        self.new_project()
        data = self.project()
        data["components"].append({"id": "ghost", "type": "sensor.nope"})
        (self.root / "efw.project.json").write_text(json.dumps(data), encoding="utf-8")
        code, out, _ = self.run_cli("build")
        self.assertEqual(code, 1)
        self.assertIn("UNKNOWN_COMPONENT", out)
        self.assertFalse((self.root / "generated" / "CMakeLists.txt").exists())

    def test_build_generates_before_toolchain_check(self) -> None:
        self.new_project()
        code, _, _ = self.run_cli("build")
        self.assertIn(code, (0, 1, 3))
        self.assertTrue((self.root / "generated" / "CMakeLists.txt").is_file())


class KeilTest(CliCase):
    def test_keil_json_lists_sources_without_host_platform(self) -> None:
        self.new_project()
        code, out, _ = self.run_cli("keil", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertIn("generated/efw_generated.c", data["sources"])
        self.assertIn("../efw/src/efw_all.c", data["sources"])
        self.assertIn("Core/Src/main.c", data["sources"])
        self.assertFalse(any(item.endswith("platform/host.c") for item in data["sources"]))
        self.assertIn("generated", data["include_dirs"])
        self.assertEqual(data["platform_init"], "efw_platform_host_init")

    def test_keil_text_mentions_uvprojx_untouched(self) -> None:
        self.new_project()
        code, out, _ = self.run_cli("keil")
        self.assertEqual(code, 0)
        self.assertIn("不会修改 .uvprojx", out)
        self.assertIn("efw/src/efw_all.c", out)


class KeilLogTest(unittest.TestCase):
    def test_parse_build_log_reads_last_summary(self) -> None:
        text = "Build started.\n0 Error(s), 1611 Warning(s).\n3 Error(s), 2 Warning(s).\n"
        self.assertEqual(keil.parse_build_log(text), (3, 2))

    def test_parse_build_log_without_summary(self) -> None:
        self.assertEqual(keil.parse_build_log("fatal error"), (None, None))


UVPROJX = r"""<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<Project>
  <SchemaVersion>2.1</SchemaVersion>
  <Targets>
    <Target>
      <TargetName>Debug</TargetName>
      <TargetOption>
        <TargetArmAds>
          <Cads>
            <VariousControls>
              <Define>USE_HAL_DRIVER</Define>
              <IncludePath>..\Core\Inc</IncludePath>
            </VariousControls>
          </Cads>
        </TargetArmAds>
      </TargetOption>
      <Groups>
        <Group>
          <GroupName>Application</GroupName>
          <Files>
            <File>
              <FileName>main.c</FileName>
              <FileType>1</FileType>
              <FilePath>..\Core\Src\main.c</FilePath>
            </File>
          </Files>
        </Group>
      </Groups>
    </Target>
  </Targets>
</Project>
"""


class KeilWriteTest(CliCase):
    def setUp(self) -> None:
        super().setUp()
        self.new_project()
        self.mdk = self.root / "mdk"
        self.mdk.mkdir()
        self.path = self.mdk / "demo.uvprojx"
        self.path.write_text(UVPROJX, encoding="utf-8")

    def uvprojx(self) -> ET.Element:
        return ET.fromstring(self.path.read_bytes())

    def test_write_adds_group_files_includes_and_defines(self) -> None:
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 0)
        self.assertIn("已写入", out)

        root = self.uvprojx()
        paths = [node.text for node in root.iter("FilePath")]
        self.assertIn(r"..\generated\efw_generated.c", paths)
        self.assertIn(r"..\..\efw\src\efw_all.c", paths)
        self.assertNotIn(r"..\..\efw\src\platform\host.c", paths)
        self.assertEqual(paths.count(r"..\Core\Src\main.c"), 1)

        group = next(
            item for item in root.iter("Group")
            if (item.findtext("GroupName") or "").strip() == "EFW"
        )
        names = [node.text for node in group.iter("FileName")]
        self.assertIn("efw_generated.c", names)
        self.assertIn("efw_app_entry.c", names)

        controls = root.find("./Targets/Target/TargetOption/TargetArmAds/Cads/VariousControls")
        includes = controls.findtext("IncludePath").split(";")
        self.assertIn(r"..\Core\Inc", includes)
        self.assertIn(r"..\..\efw\include", includes)
        self.assertIn(r"..\..\efw\src", includes)
        defines = controls.findtext("Define").split(",")
        self.assertIn("USE_HAL_DRIVER", defines)
        self.assertIn("EFW_USER_CONFIG=<efw_user_config.h>", defines)

    def test_write_adds_ac6_warning_flags_only_for_ac6(self) -> None:
        ac6 = UVPROJX.replace(
            "<TargetName>Debug</TargetName>",
            "<TargetName>Debug</TargetName>\n      <uAC6>1</uAC6>",
        )
        self.path.write_text(ac6, encoding="utf-8")
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 0)
        self.assertIn("+ 选项 -Wno-unsafe-buffer-usage", out)

        controls = self.uvprojx().find(
            "./Targets/Target/TargetOption/TargetArmAds/Cads/VariousControls"
        )
        self.assertEqual(
            controls.findtext("MiscControls").split(),
            ["-Wno-unsafe-buffer-usage", "-Wno-padded"],
        )

        once = self.path.read_bytes()
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 0)
        self.assertIn("无需修改", out)
        self.assertEqual(self.path.read_bytes(), once)

    def test_write_keeps_ac5_misc_controls_untouched(self) -> None:
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 0)
        self.assertNotIn("+ 选项", out)

        controls = self.uvprojx().find(
            "./Targets/Target/TargetOption/TargetArmAds/Cads/VariousControls"
        )
        self.assertIsNone(controls.find("MiscControls"))

    def test_reports_missing_platform_init(self) -> None:
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx")
        self.assertEqual(code, 0)
        self.assertIn("未在工程源文件中找到定义", out)

    def test_detects_platform_init_definition(self) -> None:
        main = self.root / "Core" / "Src" / "main.c"
        main.write_text(
            main.read_text(encoding="utf-8")
            + "\nvoid efw_platform_host_init(void)\n{\n}\n",
            encoding="utf-8",
        )
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx")
        self.assertEqual(code, 0)
        self.assertIn("已找到定义", out)

    def test_write_normalizes_declaration_and_leaves_no_temp(self) -> None:
        self.path.write_bytes(
            UVPROJX.replace('encoding="UTF-8"', 'encoding="ISO-8859-1"').encode("utf-8")
        )
        code, _, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 0)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('encoding="UTF-8"', text)
        self.assertNotIn("ISO-8859-1", text)
        self.assertFalse((self.mdk / "demo.uvprojx.efw.tmp").exists())

    def test_build_reports_missing_uv4(self) -> None:
        code, out, _ = self.run_cli(
            "keil", "--uvprojx", "mdk/demo.uvprojx", "--build",
            "--uv4", "no-such-uv4.exe",
        )
        self.assertEqual(code, 3)
        self.assertIn("KEIL_UNSUPPORTED", out)

    def test_build_result_is_reported(self) -> None:
        fake = {
            "ok": True,
            "exit": 0,
            "errors": 0,
            "warnings": 74,
            "log": "mdk/demo-efw-build.log",
            "uv4": "UV4.exe",
        }
        with mock.patch("efw_studio.studio.keil.build", return_value=fake):
            code, out, _ = self.run_cli(
                "keil", "--uvprojx", "mdk/demo.uvprojx", "--build", "--json"
            )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["build"]["warnings"], 74)

    def test_failed_build_returns_error(self) -> None:
        fake = {
            "ok": False,
            "exit": 2,
            "errors": 2,
            "warnings": 0,
            "log": "mdk/demo-efw-build.log",
            "uv4": "UV4.exe",
        }
        with mock.patch("efw_studio.studio.keil.build", return_value=fake):
            code, out, _ = self.run_cli(
                "keil", "--uvprojx", "mdk/demo.uvprojx", "--build", "--json"
            )
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(data["errors"][0]["code"], "BUILD_FAILED")

    def test_preview_does_not_write_and_second_run_is_idempotent(self) -> None:
        before = self.path.read_bytes()
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx")
        self.assertEqual(code, 0)
        self.assertIn("预览，未写入", out)
        self.assertEqual(self.path.read_bytes(), before)

        self.assertEqual(
            self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")[0], 0
        )
        once = self.path.read_bytes()
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 0)
        self.assertIn("无需修改", out)
        self.assertIn("已同步", out)
        self.assertEqual(self.path.read_bytes(), once)

    def test_write_rejects_broken_xml_without_touching_file(self) -> None:
        self.path.write_text("<Project><Targets>", encoding="utf-8")
        before = self.path.read_bytes()
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 1)
        self.assertIn("KEIL_PROJECT_INVALID", out)
        self.assertEqual(self.path.read_bytes(), before)

    def test_write_rejects_unknown_target(self) -> None:
        code, out, _ = self.run_cli(
            "keil", "--uvprojx", "mdk/demo.uvprojx", "--target", "Release", "--write"
        )
        self.assertEqual(code, 1)
        self.assertIn("KEIL_TARGET_MISSING", out)
        self.assertIn("Debug", out)

    def test_write_requires_existing_project(self) -> None:
        code, out, _ = self.run_cli("keil", "--uvprojx", "mdk/none.uvprojx", "--write")
        self.assertEqual(code, 1)
        self.assertIn("KEIL_PROJECT_MISSING", out)
        self.assertFalse((self.mdk / "none.uvprojx").exists())

    def test_write_discovers_single_project(self) -> None:
        code, out, _ = self.run_cli("keil", "--write")
        self.assertEqual(code, 0)
        self.assertIn("mdk/demo.uvprojx", out)


    def test_write_follows_existing_slash_style(self) -> None:
        self.path.write_text(UVPROJX.replace("\\", "/"), encoding="utf-8")
        code, _, _ = self.run_cli("keil", "--uvprojx", "mdk/demo.uvprojx", "--write")
        self.assertEqual(code, 0)
        paths = [node.text for node in self.uvprojx().iter("FilePath")]
        self.assertIn("../generated/efw_generated.c", paths)
        self.assertIn("../..//efw/src/efw_all.c".replace("//", "/"), paths)
        self.assertEqual(len([item for item in paths if item.lower().endswith("main.c")]), 1)
        controls = self.uvprojx().find(
            "./Targets/Target/TargetOption/TargetArmAds/Cads/VariousControls"
        )
        self.assertIn("../../efw/include", controls.findtext("IncludePath").split(";"))


if __name__ == "__main__":
    unittest.main()