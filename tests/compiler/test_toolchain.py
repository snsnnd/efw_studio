"""可信工具链索引：aux-info 解析、Keil 上下文与真实样本。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.project import list_files
from efw_studio.source.c_provider import collect_facts, collect_header_facts
from efw_studio.source.snapshot import read_source_files
from efw_studio.source.toolchain import (
    build_context,
    collect_record_facts,
    detect_toolchain,
    index_header_unit,
    parse_aux_info,
    read_keil_build,
    referenced_record_headers,
)

REPO = Path(__file__).resolve().parents[2]
DEMO = REPO / "examples" / "component_binding_demo"
TRACKER = REPO / "examples" / "zhixianxunji" / "mishiduobao_f103"
TOOL = detect_toolchain()

AUX = """/* src/components.h:3:NC */ extern void read_temperature (SensorContext * ctx);
/* src/components.c:7:NF */ extern void read_temperature (SensorContext * ctx);
/* src/components.c:20:NF */ extern unsigned int sample_count (void);
/* /usr/include/stdio.h:1:NC */ extern int printf (const char * fmt, ...);
/* src/components.c:30:NF */ extern void (*callback) (int);
"""


class AuxInfoTest(unittest.TestCase):
    def test_only_project_facts_are_kept(self) -> None:
        facts = parse_aux_info(AUX, ("src/components.c", "src/components.h"))
        self.assertEqual(
            [(item.name, item.definition, item.params) for item in facts],
            [
                ("read_temperature", False, ("SensorContext*",)),
                ("read_temperature", True, ("SensorContext*",)),
                ("sample_count", True, ()),
            ],
        )
        self.assertTrue(all(item.confidence == "verified" for item in facts))
        self.assertEqual([item.name for item in facts if item.name == "printf"], [])

    def test_absolute_paths_match_known_sources(self) -> None:
        text = "/* /mnt/d/proj/src/a.c:4:NF */ extern void tick (void);\n"
        facts = parse_aux_info(text, ("src/a.c",))
        self.assertEqual([item.name for item in facts], ["tick"])
        self.assertEqual(facts[0].path, "src/a.c")

    def test_declaration_only_is_not_a_definition(self) -> None:
        facts = parse_aux_info("/* src/a.h:2:NC */ extern void tick (void);\n", ("src/a.h",))
        self.assertFalse(facts[0].definition)

    def test_return_type_qualifiers_are_normalized(self) -> None:
        text = (
            "/* src/a.h:2:NC */ extern void handler (void);\n"
            "/* src/a.c:5:NF */ extern volatile void handler (void);\n"
        )
        self.assertEqual({item.return_type for item in parse_aux_info(text, ("src/a.c", "src/a.h"))}, {"void"})



class KeilBuildTest(unittest.TestCase):
    def test_reads_first_target_defines_and_includes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "MDK").mkdir()
            (root / "Core" / "Inc").mkdir(parents=True)
            project = root / "MDK" / "demo.uvprojx"
            project.write_text(
                """<?xml version="1.0"?>
<Project><Targets><Target><TargetName>demo</TargetName>
<Cpu>CPUTYPE("Cortex-M3")</Cpu>
<TargetOption><TargetArmAds><Cads><VariousControls>
<Define>USE_HAL_DRIVER, STM32F103xB, EFW_ENABLE_COMM=0</Define>
<IncludePath>../Core/Inc</IncludePath>
</VariousControls></Cads></TargetArmAds></TargetOption>
</Target></Targets></Project>""",
                encoding="utf-8",
            )
            context = read_keil_build(root, "MDK/demo.uvprojx")
            self.assertIsNotNone(context)
            self.assertEqual(
                dict(context.defines),
                {"USE_HAL_DRIVER": "1", "STM32F103xB": "1", "EFW_ENABLE_COMM": "0"},
            )
            self.assertEqual(context.include_roots, (str((root / "Core" / "Inc").resolve()),))
            self.assertEqual(context.target_args, ("-mcpu=cortex-m3", "-mthumb"))

    def test_missing_project_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(read_keil_build(Path(tmp), "MDK/missing.uvprojx"))


@unittest.skipUnless(TOOL is not None, "没有可用的 C 工具链（EFW_CC/arm-none-eabi-gcc/gcc）")
class ComponentDemoIndexTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = DEMO
        self.model = json.loads((self.root / "efw.json").read_text(encoding="utf-8"))
        self.files, diagnostics = read_source_files(self.root, list_files(self.root, self.model, scan=True))
        self.assertEqual(diagnostics, ())
        self.context = build_context(self.model, self.root)

    def test_functions_are_verified(self) -> None:
        facts, warnings = collect_facts(self.files, self.context, self.root, TOOL)
        self.assertEqual(warnings, ())
        definitions = {item.name for item in facts if item.definition and item.confidence == "verified"}
        self.assertTrue({"read_temperature", "scale_temperature", "write_temperature"} <= definitions)
        temperature = next(item for item in facts if item.name == "read_temperature" and item.definition)
        self.assertEqual(temperature.params, ("SensorContext*",))

    def test_record_fields_are_verified(self) -> None:
        header = next(item for item in self.files if item.path == "src/components.h")
        records = collect_record_facts(self.root, ((header.path, header.content),), self.context, TOOL)
        sensor = next(item for item in records if item.name == "SensorContext")
        self.assertEqual(sensor.confidence, "verified")
        self.assertEqual([field.name for field in sensor.fields], ["scale", "last_value"])
        self.assertEqual({field.value_type for field in sensor.fields}, {"f32"})


@unittest.skipUnless(TOOL is not None, "没有可用的 C 工具链（EFW_CC/arm-none-eabi-gcc/gcc）")
class HeaderIndexTest(unittest.TestCase):
    def test_static_inline_functions_in_header_are_verified(self) -> None:
        # WSL 进程退出后可能短暂占用 cwd；忽略清理错误避免 Windows 测试抖动。
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "inc").mkdir()
            (root / "inc" / "hooks.h").write_text(
                "static inline int hook(int value) { return value + 1; }\n",
                encoding="utf-8",
            )
            context = build_context({"version": 2}, root)
            result = index_header_unit(
                root, "inc/hooks.h", context, TOOL, known_paths=("inc/hooks.h",)
            )
            self.assertTrue(result.ok, msg=result.detail)
            hook = next(item for item in result.facts if item.name == "hook")
            self.assertTrue(hook.definition)
            self.assertEqual(hook.confidence, "verified")
            self.assertEqual(hook.params, ("int",))

    def test_uncompilable_header_reports_failure(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "broken.h").write_text("#error nope\n", encoding="utf-8")
            context = build_context({"version": 2}, root)
            result = index_header_unit(root, "broken.h", context, TOOL, known_paths=("broken.h",))
            self.assertFalse(result.ok)
            self.assertEqual(result.reason, "toolchain-compile-error")


@unittest.skipUnless(TOOL is not None, "没有可用的 C 工具链（EFW_CC/arm-none-eabi-gcc/gcc）")
class LegacyFallbackTest(unittest.TestCase):
    def test_pycparser_fallback_is_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "app.c").write_text("void tick(void) {}\n", encoding="utf-8")
            files, diagnostics = read_source_files(root, ["src/app.c"])
            self.assertEqual(diagnostics, ())
            facts, warnings = collect_facts(files)
            self.assertEqual(warnings, ())
            self.assertTrue(facts)
            self.assertTrue(all(item.confidence == "discovery" for item in facts))


class TrackerHeaderTest(unittest.TestCase):
    def test_hook_functions_are_verified_from_payload_header(self) -> None:
        model = json.loads((TRACKER / "efw.json").read_text(encoding="utf-8"))
        files, diagnostics = read_source_files(TRACKER, list_files(TRACKER, model, scan=True))
        self.assertEqual(diagnostics, ())
        headers = referenced_record_headers(model, files)
        self.assertIn("Core/Inc/efw_messages.h", [path for path, _ in headers])
        context = build_context(model, TRACKER)
        facts, warnings = collect_header_facts(
            headers,
            context,
            TRACKER,
            TOOL,
            known_paths={item.path for item in files},
        )
        self.assertEqual(warnings, ())
        hooks = {
            item.name
            for item in facts
            if item.definition and item.confidence == "verified" and item.name.startswith("Efw_")
        }
        self.assertEqual(
            hooks,
            {
                "Efw_SensorSample_FromContext",
                "Efw_SensorSample_ToContext",
                "Efw_MotorCommand_FromContext",
                "Efw_MotorCommand_ToContext",
                "Efw_RobotStatus_FromContext",
                "Efw_RobotStatus_ToContext",
            },
        )


if __name__ == "__main__":
    unittest.main()
