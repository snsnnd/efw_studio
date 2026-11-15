"""生成器用例：确定性、USER CODE 合并、manifest 与 --check。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.studio import errors as E
from efw_studio.studio import generator
from efw_studio.studio.catalog import Catalog
from efw_studio.studio.errors import StudioError
from efw_studio.studio.model import Project, write_json_atomic

REPO = Path(__file__).resolve().parents[2]
EFW_ROOT = REPO / "efw"
ENTRY = "efw_app_entry.c"


def project_data() -> dict:
    return {
        "schema": 1,
        "efw": {"path": str(EFW_ROOT)},
        "target": {"mcu": "stm32f103c8", "core": "cortex-m3", "flash_kb": 64, "ram_kb": 20},
        "sources": {"app": "Core/Src/main.c", "generated_dir": "generated"},
        "components": [
            {"id": "adc1", "type": "hal.adc", "params": {"bus_id": 1},
             "impl": {"file": "Core/Src/adc1_impl.c"}},
            {"id": "line1", "type": "sensor.line_tracking",
             "io": {"main": "hal:adc1"}, "params": {"channel_count": 4},
             "impl": {"file": "Core/Src/line1_impl.c"}},
            {"id": "pid1", "type": "algo.pid", "params": {"kp": 1.4}},
        ],
    }


class GenCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(dir=REPO)
        self.root = Path(self._tmp.name)
        self.catalog = Catalog.load(EFW_ROOT)
        self.project = Project(self.root / "efw.project.json", project_data())
        write_json_atomic(self.project.path, self.project.data)
        app = self.root / "Core" / "Src" / "main.c"
        app.parent.mkdir(parents=True, exist_ok=True)
        app.write_text("int main(void) { return 0; }\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def generate(self, **kwargs):
        return generator.generate(self.project, self.catalog, **kwargs)

    def entry_path(self) -> Path:
        return self.root / "generated" / ENTRY

    def test_writes_all_files_and_manifest(self) -> None:
        result = self.generate()
        expected = {
            "efw_user_config.h", "efw_generated.h", "efw_generated.c",
            "efw_app_entry.h", ENTRY, "CMakeLists.txt",
        }
        self.assertTrue(expected.issubset(set(result.written)))
        self.assertTrue((self.root / "Core" / "Src" / "adc1_impl.c").is_file())
        self.assertTrue((self.root / "Core" / "Src" / "line1_impl.c").is_file())
        manifest = (self.root / "generated" / ".efw-manifest").read_text(encoding="utf-8")
        self.assertIn("efw_generated.c", manifest)

    def test_generate_survives_cross_drive_paths(self) -> None:
        with mock.patch(
            "efw_studio.studio.model.os.path.relpath",
            side_effect=ValueError("path is on mount 'D:', start on mount 'C:'"),
        ):
            result = self.generate()
        self.assertTrue(self.entry_path().is_file())
        cmake = (self.root / "generated" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn(EFW_ROOT.as_posix(), cmake)
        self.assertIn("efw_all.c", cmake)
        self.assertTrue(result.written)

    def test_generation_is_deterministic(self) -> None:
        self.generate()
        first = {
            path.name: path.read_bytes()
            for path in (self.root / "generated").iterdir()
            if path.is_file()
        }
        self.generate()
        second = {
            path.name: path.read_bytes()
            for path in (self.root / "generated").iterdir()
            if path.is_file()
        }
        self.assertEqual(first, second)

    def test_check_in_sync_then_detects_edit(self) -> None:
        self.generate()
        self.assertEqual(self.generate(check=True).differences, [])

        target = self.root / "generated" / "efw_generated.c"
        target.write_text(target.read_text(encoding="utf-8") + "\n/* hand edit */\n", encoding="utf-8")
        self.assertIn("efw_generated.c", self.generate(check=True).differences)

    def test_user_code_region_is_preserved(self) -> None:
        self.generate()
        text = self.entry_path().read_text(encoding="utf-8")
        text = text.replace(
            "    /* USER CODE END EFW_SETUP */",
            "    /* marker:keep-me */\n    /* USER CODE END EFW_SETUP */",
        )
        self.entry_path().write_text(text, encoding="utf-8", newline="\n")
        self.generate()
        self.assertIn("marker:keep-me", self.entry_path().read_text(encoding="utf-8"))

    def test_broken_user_region_is_rejected_without_writes(self) -> None:
        self.generate()
        before = self.entry_path().read_bytes()
        text = self.entry_path().read_text(encoding="utf-8").replace(
            "    /* USER CODE END EFW_SETUP */", ""
        )
        self.entry_path().write_text(text, encoding="utf-8", newline="\n")
        with self.assertRaises(StudioError) as caught:
            self.generate()
        self.assertEqual(caught.exception.code, E.USER_REGION_BROKEN)
        self.assertEqual(self.entry_path().read_bytes(), text.encode("utf-8"))

    def test_duplicate_user_region_is_rejected(self) -> None:
        self.generate()
        text = self.entry_path().read_text(encoding="utf-8").replace(
            "    /* USER CODE END EFW_SETUP */",
            "    /* USER CODE END EFW_SETUP */\n\n"
            "/* USER CODE BEGIN EFW_SETUP */\nsecond copy\n/* USER CODE END EFW_SETUP */",
        )
        self.entry_path().write_text(text, encoding="utf-8", newline="\n")
        with self.assertRaises(StudioError) as caught:
            self.generate()
        self.assertEqual(caught.exception.code, E.USER_REGION_BROKEN)

    def test_unknown_region_goes_to_orphan(self) -> None:
        self.generate()
        text = self.entry_path().read_text(encoding="utf-8").replace(
            "    /* USER CODE END EFW_SETUP */",
            "    /* USER CODE END EFW_SETUP */\n\n"
            "/* USER CODE BEGIN EFW_LEGACY */\nlegacy content\n/* USER CODE END EFW_LEGACY */",
        )
        self.entry_path().write_text(text, encoding="utf-8", newline="\n")
        result = self.generate()
        self.assertIn(E.USER_REGION_DROPPED, {item["code"] for item in result.warnings})
        orphan = self.root / "generated" / ".efw-orphan"
        self.assertIn("legacy content", orphan.read_text(encoding="utf-8"))
        self.assertNotIn("legacy content", self.entry_path().read_text(encoding="utf-8"))

    def test_crlf_does_not_count_as_difference(self) -> None:
        self.generate()
        text = self.entry_path().read_text(encoding="utf-8")
        self.entry_path().write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
        self.assertEqual(self.generate(check=True).differences, [])

    def test_dry_run_writes_nothing(self) -> None:
        result = self.generate(dry_run=True)
        self.assertTrue(result.written)
        self.assertFalse((self.root / "generated" / "efw_generated.c").exists())

    def test_stale_manifest_file_is_removed(self) -> None:
        self.generate()
        stale = self.root / "generated" / "old.c"
        stale.write_text("old\n", encoding="utf-8")
        import json

        manifest = self.root / "generated" / ".efw-manifest"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["files"].append("old.c")
        manifest.write_text(json.dumps(data), encoding="utf-8")
        result = self.generate()
        self.assertIn("old.c", result.removed)
        self.assertFalse(stale.exists())

    def test_invalid_project_is_rejected_before_writes(self) -> None:
        self.project.data["components"].append({"id": "ghost", "type": "sensor.nope"})
        with self.assertRaises(E.ValidationFailed):
            self.generate()
        self.assertFalse((self.root / "generated").exists())

    def test_comm_instance_generates_hal_name_and_impl(self) -> None:
        self.project.data["components"].append(
            {"id": "uart1", "type": "hal.uart", "params": {"bus_id": 1}}
        )
        self.project.data["components"].append(
            {"id": "dbg", "type": "comm.uart", "io": {"main": "hal:uart1"}}
        )
        write_json_atomic(self.project.path, self.project.data)
        result = self.generate()
        text = (self.root / "generated" / "efw_generated.c").read_text(encoding="utf-8")
        self.assertIn('dbg_ops.hal_name = "uart1";', text)
        self.assertIn("efw_comm_register(&dbg_ops)", text)
        self.assertIn('efw_comm_get_handle("dbg"', text)
        header = (self.root / "generated" / "efw_generated.h").read_text(encoding="utf-8")
        self.assertIn('#include "efw/comm/comm.h"', header)
        impl = self.root / "Core" / "Src" / "dbg_impl.c"
        self.assertTrue(impl.is_file())
        self.assertIn("dbg_send", impl.read_text(encoding="utf-8"))
        self.assertIn("Core/Src/dbg_impl.c", result.created)

    def test_emit_fields_drive_ops_and_registration(self) -> None:
        entry = json.loads(json.dumps(self.catalog.entries["sensor.line_tracking"]))
        entry["emit"].update(
            {
                "ops_type": "my_sensor_ops_t",
                "register": "my_sensor_register",
                "ops_symbol": "{id}_custom_ops",
            }
        )
        self.catalog.entries["sensor.line_tracking"] = entry
        files, _, _, _ = generator.render(self.project, self.catalog)
        source = files["efw_generated.c"]
        self.assertIn("static my_sensor_ops_t line1_custom_ops = {", source)
        self.assertIn("status = my_sensor_register(&line1_custom_ops);", source)

    def test_source_hash_tracks_sources(self) -> None:
        other = Project(self.project.path, json.loads(json.dumps(self.project.data)))
        other.data["sources"]["app"] = "Board/main.c"
        self.assertNotEqual(
            generator.source_hash(self.project, self.catalog),
            generator.source_hash(other, self.catalog),
        )

    def test_invalid_impl_path_is_rejected_before_writes(self) -> None:
        self.project.data["components"][0]["impl"]["file"] = "../outside.c"
        write_json_atomic(self.project.path, self.project.data)
        with self.assertRaises(StudioError) as caught:
            self.generate()
        self.assertEqual(caught.exception.code, E.PATH_INVALID)
        self.assertFalse((self.root / "generated" / "efw_generated.c").exists())

    def test_generated_uses_natural_signatures_and_adapters(self) -> None:
        self.generate()
        text = (self.root / "generated" / "efw_generated.c").read_text(encoding="utf-8")
        self.assertIn("extern efw_status_t line1_read(efw_line_tracking_data_t *out);", text)
        self.assertIn("static efw_status_t line1_read_cb(void *ctx, void *out, uint16_t out_size)", text)
        self.assertIn("return line1_read((efw_line_tracking_data_t *)out);", text)
        self.assertIn("extern efw_status_t adc1_read(uint8_t *buf, uint16_t len, uint16_t *actual);", text)
        self.assertIn("EFW_STUDIO_WEAK efw_status_t adc1_init(void)", text)
        self.assertIn("EFW_STUDIO_WEAK void *adc1_ctx = &adc1_ctx_storage;", text)
        self.assertNotIn("adc1_read(void *ctx", text)

    def test_target_toolchain_emits_bare_metal_artifacts(self) -> None:
        self.project.data["target"]["toolchain"] = "arm-none-eabi"
        write_json_atomic(self.project.path, self.project.data)
        self.generate()
        generated = self.root / "generated"
        for name in ("startup.c", "linker.ld", "efw_target_platform.c", "efw_target_platform.h"):
            self.assertTrue((generated / name).is_file(), name)
        cmake = (generated / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("-mcpu=cortex-m3 -mthumb -mfloat-abi=soft", cmake)
        self.assertIn("-T${CMAKE_CURRENT_SOURCE_DIR}/linker.ld", cmake)
        self.assertIn("efw_target_platform.c", cmake)
        self.assertNotIn("platform/host.c", cmake)
        self.assertIn("EFW_ENABLE_HAL_STM32=0", cmake)
        entry = (generated / ENTRY).read_text(encoding="utf-8")
        self.assertIn("efw_platform_bare_init", entry)
        self.assertIn('#include "efw_target_platform.h"', entry)
        linker = (generated / "linker.ld").read_text(encoding="utf-8")
        self.assertIn("LENGTH = 64K", linker)
        self.assertIn("LENGTH = 20K", linker)

    def test_target_toolchain_keeps_host_build_untouched(self) -> None:
        self.generate()
        cmake = (self.root / "generated" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("platform/host.c", cmake)
        self.assertNotIn("-mcpu=", cmake)
        self.assertFalse((self.root / "generated" / "linker.ld").exists())

    def test_cmake_lists_uses_custom_impl_file(self) -> None:
        self.project.data["components"][1]["impl"] = {"file": "board/line1_impl.c"}
        write_json_atomic(self.project.path, self.project.data)
        self.generate()
        text = (self.root / "generated" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("../board/line1_impl.c", text)
        self.assertNotIn("../Core/Src/line1_impl.c", text)

    def test_custom_platform_init_is_used_by_entry(self) -> None:
        self.project.data["sources"]["platform_init"] = "board_platform_init"
        self.project.data["sources"]["platform_header"] = "board/board.h"
        self.project.data["target"]["toolchain"] = "arm-none-eabi"
        write_json_atomic(self.project.path, self.project.data)
        self.generate()
        entry = self.entry_path().read_text(encoding="utf-8")
        self.assertIn("efw_app_prepare(&g_efw_app, board_platform_init)", entry)
        self.assertIn('#include "board/board.h"', entry)
        self.assertNotIn("efw_platform_host_init", entry)
        sources = generator.keil_manifest(self.project, self.catalog)["sources"]
        self.assertIn("generated/efw_runtime.c", sources)
        self.assertNotIn("generated/efw_target_platform.c", sources)

    def test_generated_platform_is_kept_for_bare_metal(self) -> None:
        self.project.data["target"]["toolchain"] = "arm-none-eabi"
        write_json_atomic(self.project.path, self.project.data)
        self.generate()
        manifest = generator.keil_manifest(self.project, self.catalog)
        self.assertEqual(manifest["platform_init"], "efw_platform_host_init")
        self.assertIn("generated/efw_runtime.c", manifest["sources"])
        self.assertIn("generated/efw_target_platform.c", manifest["sources"])

    def test_keil_manifest_lists_sources_without_host_platform(self) -> None:
        manifest = generator.keil_manifest(self.project, self.catalog)
        self.assertIn("generated/efw_generated.c", manifest["sources"])
        self.assertIn("../efw/src/efw_all.c", manifest["sources"])
        self.assertIn("Core/Src/main.c", manifest["sources"])
        self.assertIn("Core/Src/adc1_impl.c", manifest["sources"])
        self.assertNotIn("../efw/src/platform/host.c", manifest["sources"])
        self.assertIn("generated", manifest["include_dirs"])
        self.assertTrue(any(item.endswith("efw/include") for item in manifest["include_dirs"]))
        self.assertEqual(manifest["platform_init"], "efw_platform_host_init")
        self.assertTrue(any("不会修改 .uvprojx" in note for note in manifest["notes"]))

    def test_weak_symbol_macro_covers_keil_and_iar(self) -> None:
        self.generate()
        text = (self.root / "generated" / "efw_generated.c").read_text(encoding="utf-8")
        self.assertIn("#if defined(__GNUC__) || defined(__clang__)", text)
        self.assertIn("#elif defined(__CC_ARM)", text)
        self.assertIn("#define EFW_STUDIO_WEAK __weak", text)
        self.assertIn("#elif defined(__ICCARM__) || defined(__IAR_SYSTEMS_ICC__)", text)

    def test_impl_skeleton_is_natural_and_omits_optional_slots(self) -> None:
        self.generate()
        impl = (self.root / "Core" / "Src" / "line1_impl.c").read_text(encoding="utf-8")
        self.assertIn("efw_status_t line1_read(efw_line_tracking_data_t *out)", impl)
        self.assertIn("efw_status_t line1_init(void);", impl)
        self.assertNotIn("void *line1_ctx", impl)
        self.assertNotIn("efw_status_t line1_init(void)\n{", impl)

        adc = (self.root / "Core" / "Src" / "adc1_impl.c").read_text(encoding="utf-8")
        self.assertIn("efw_status_t adc1_read(uint8_t *buf, uint16_t len, uint16_t *actual)", adc)
        self.assertNotIn("efw_status_t adc1_ioctl(uint32_t cmd, void *arg)\n{", adc)

    def test_impl_skeleton_includes_base_header(self) -> None:
        self.project.data["components"].append(
            {"id": "imu1", "type": "sensor.imu", "io": {"main": "hal:adc1"}}
        )
        write_json_atomic(self.project.path, self.project.data)
        self.generate()
        impl = (self.root / "Core" / "Src" / "imu1_impl.c").read_text(encoding="utf-8")
        self.assertIn('#include "efw/device/sensor.h"', impl)
        self.assertLess(
            impl.index('#include "efw/device/sensor.h"'),
            impl.index('#include "efw/device/sensor/imu.h"'),
        )

    def test_impl_slot_renames_user_function(self) -> None:
        self.project.data["components"][0]["impl"]["read"] = "board_adc_read"
        write_json_atomic(self.project.path, self.project.data)
        self.generate()
        text = (self.root / "generated" / "efw_generated.c").read_text(encoding="utf-8")
        self.assertIn("extern efw_status_t board_adc_read(uint8_t *buf, uint16_t len, uint16_t *actual);", text)
        self.assertIn("return board_adc_read((uint8_t *)buf, len, actual);", text)
        impl = (self.root / "Core" / "Src" / "adc1_impl.c").read_text(encoding="utf-8")
        self.assertIn("efw_status_t board_adc_read(uint8_t *buf, uint16_t len, uint16_t *actual)", impl)


if __name__ == "__main__":
    unittest.main()
