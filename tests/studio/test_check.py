"""checker 校验层用例：每个错误码至少覆盖一次。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.studio import checker
from efw_studio.studio.catalog import Catalog
from efw_studio.studio.model import Project

REPO = Path(__file__).resolve().parents[2]
EFW_ROOT = REPO / "efw"


def base_project(components=None, **overrides) -> dict:
    data = {
        "schema": 1,
        "efw": {"path": str(EFW_ROOT)},
        "target": {"mcu": "stm32f103c8", "core": "cortex-m3", "flash_kb": 64, "ram_kb": 20},
        "sources": {"app": "Core/Src/main.c", "generated_dir": "generated"},
        "components": list(components or []),
    }
    data.update(overrides)
    return data


class CheckCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(dir=REPO)
        self.root = Path(self._tmp.name)
        self.catalog = Catalog.load(EFW_ROOT)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def validate(self, data: dict, create_app: bool = True) -> tuple[list[dict], list[dict]]:
        if create_app:
            app = self.root / data.get("sources", {}).get("app", "Core/Src/main.c")
            app.parent.mkdir(parents=True, exist_ok=True)
            app.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        project = Project(self.root / "efw.project.json", data)
        return checker.validate(project, self.catalog)

    def codes(self, data: dict) -> set[str]:
        errors, _ = self.validate(data)
        return {item["code"] for item in errors}

    def test_valid_minimal_project(self) -> None:
        errors, _ = self.validate(base_project())
        self.assertEqual(errors, [])

    def test_schema_version(self) -> None:
        self.assertIn("SCHEMA_VERSION", self.codes(base_project(schema=99)))

    def test_bad_id(self) -> None:
        data = base_project([{"id": "Line1", "type": "hal.adc"}])
        self.assertIn("BAD_ID", self.codes(data))

    def test_duplicate_id(self) -> None:
        data = base_project(
            [{"id": "adc1", "type": "hal.adc"}, {"id": "adc1", "type": "hal.adc"}]
        )
        self.assertIn("DUPLICATE_ID", self.codes(data))

    def test_unknown_toolchain_is_rejected(self) -> None:
        data = base_project()
        data["target"]["toolchain"] = "keil-ac5"
        self.assertIn("TARGET_UNSUPPORTED", self.codes(data))

    def test_arm_none_eabi_toolchain_is_valid(self) -> None:
        data = base_project()
        data["target"]["toolchain"] = "arm-none-eabi"
        errors, _ = self.validate(data)
        self.assertEqual(errors, [])

    def test_unknown_component(self) -> None:
        data = base_project([{"id": "x", "type": "sensor.nope"}])
        self.assertIn("UNKNOWN_COMPONENT", self.codes(data))

    def test_io_required(self) -> None:
        data = base_project([{"id": "line1", "type": "sensor.line_tracking"}])
        self.assertIn("IO_REQUIRED", self.codes(data))

    def test_unknown_io_instance(self) -> None:
        data = base_project(
            [
                {"id": "line1", "type": "sensor.line_tracking", "io": {"main": "hal:ghost"}},
            ]
        )
        self.assertIn("UNKNOWN_IO", self.codes(data))

    def test_unknown_io_role(self) -> None:
        data = base_project(
            [
                {"id": "line1", "type": "sensor.line_tracking", "io": {"main": "comm:uart1"}},
                {"id": "uart1", "type": "hal.uart"},
            ]
        )
        self.assertIn("UNKNOWN_IO", self.codes(data))

    def test_too_many_extra(self) -> None:
        data = base_project(
            [
                {"id": "adc1", "type": "hal.adc"},
                {"id": "gpio1", "type": "hal.gpio"},
                {
                    "id": "us1",
                    "type": "sensor.ultrasonic",
                    "io": {"main": "hal:adc1", "extra": ["hal:gpio1", "hal:gpio1"]},
                },
            ]
        )
        self.assertIn("TOO_MANY_EXTRA", self.codes(data))

    def test_unknown_param(self) -> None:
        data = base_project(
            [{"id": "line1", "type": "sensor.line_tracking", "io": {"main": "hal:adc1"},
              "params": {"ghost": 1}}, {"id": "adc1", "type": "hal.adc"}]
        )
        self.assertIn("UNKNOWN_PARAM", self.codes(data))

    def test_scope_mismatch(self) -> None:
        data = base_project(
            [{"id": "line1", "type": "sensor.line_tracking", "io": {"main": "hal:adc1"},
              "params": {"channels": 8}}, {"id": "adc1", "type": "hal.adc"}]
        )
        self.assertIn("SCOPE_MISMATCH", self.codes(data))

    def test_param_type(self) -> None:
        data = base_project(
            [{"id": "line1", "type": "sensor.line_tracking", "io": {"main": "hal:adc1"},
              "params": {"channel_count": "8"}}, {"id": "adc1", "type": "hal.adc"}]
        )
        self.assertIn("PARAM_TYPE", self.codes(data))

    def test_param_range(self) -> None:
        data = base_project(
            [{"id": "line1", "type": "sensor.line_tracking", "io": {"main": "hal:adc1"},
              "params": {"channel_count": 99}}, {"id": "adc1", "type": "hal.adc"}]
        )
        self.assertIn("PARAM_RANGE", self.codes(data))

    def test_module_disabled(self) -> None:
        data = base_project([{"id": "adc1", "type": "hal.adc"}], modules={"hal": False})
        self.assertIn("MODULE_DISABLED", self.codes(data))

    def test_capacity_exceeded(self) -> None:
        data = base_project([{"id": "adc1", "type": "hal.adc"}], capacity={"hals": 0})
        self.assertIn("CAPACITY_EXCEEDED", self.codes(data))

    def test_target_unsupported(self) -> None:
        data = base_project()
        data["target"]["core"] = "cortex-m0"
        self.assertIn("TARGET_UNSUPPORTED", self.codes(data))

    def test_missing_sources_are_pending(self) -> None:
        data = base_project(
            [{"id": "adc1", "type": "hal.adc", "impl": {"file": "Core/Src/adc1_impl.c"}}]
        )
        errors, warnings = self.validate(data, create_app=False)
        self.assertEqual(errors, [])
        pending = {item["path"] for item in warnings if item["code"] == "SOURCE_MISSING"}
        self.assertEqual(pending, {"/sources/app", "/components/0/impl/file"})

    def test_param_is_default_warning(self) -> None:
        data = base_project(
            [{"id": "line1", "type": "sensor.line_tracking", "io": {"main": "hal:adc1"},
              "params": {"channel_count": 8}}, {"id": "adc1", "type": "hal.adc"}]
        )
        _, warnings = self.validate(data)
        self.assertIn("PARAM_IS_DEFAULT", {item["code"] for item in warnings})

    def test_generated_extra_file_warning(self) -> None:
        generated = self.root / "generated"
        generated.mkdir()
        (generated / ".efw-manifest").write_text(json.dumps({"schema": 1, "files": []}), encoding="utf-8")
        (generated / "notes.txt").write_text("hello", encoding="utf-8")
        _, warnings = self.validate(base_project())
        self.assertIn("GENERATED_EXTRA_FILE", {item["code"] for item in warnings})

    def test_impl_slot_name_must_be_valid_identifier(self) -> None:
        data = base_project(
            [{"id": "adc1", "type": "hal.adc", "impl": {"read": "efw_read"}}]
        )
        self.assertIn("IMPL_NAME_INVALID", self.codes(data))

    def test_impl_slot_accepts_camel_case_name(self) -> None:
        data = base_project(
            [{"id": "adc1", "type": "hal.adc", "impl": {"read": "adc1_Read"}}]
        )
        self.assertNotIn("IMPL_NAME_INVALID", self.codes(data))

    def test_impl_slot_must_exist_in_component(self) -> None:
        data = base_project(
            [{"id": "adc1", "type": "hal.adc", "impl": {"send": "adc1_send"}}]
        )
        self.assertIn("IMPL_NAME_INVALID", self.codes(data))

    def test_impl_names_must_be_unique(self) -> None:
        data = base_project(
            [
                {"id": "adc1", "type": "hal.adc", "impl": {"read": "board_read"}},
                {"id": "adc2", "type": "hal.adc", "impl": {"read": "board_read"}},
            ]
        )
        self.assertIn("IMPL_NAME_DUPLICATE", self.codes(data))

    def test_impl_file_must_be_non_empty_string(self) -> None:
        data = base_project([{"id": "adc1", "type": "hal.adc", "impl": {"file": 1}}])
        self.assertIn("SCHEMA_INVALID", self.codes(data))

    def test_impl_file_must_stay_inside_project(self) -> None:
        data = base_project(
            [{"id": "adc1", "type": "hal.adc", "impl": {"file": "../outside.c"}}]
        )
        errors, _ = self.validate(data, create_app=False)
        invalid = [item for item in errors if item["code"] == "PATH_INVALID"]
        self.assertEqual([item["path"] for item in invalid], ["/components/0/impl/file"])

    def test_sources_must_stay_inside_project(self) -> None:
        for key, value in (("app", "/abs/main.c"), ("generated_dir", "../gen")):
            data = base_project()
            data["sources"][key] = value
            errors, _ = self.validate(data, create_app=False)
            invalid = [item for item in errors if item["code"] == "PATH_INVALID"]
            self.assertEqual([item["path"] for item in invalid], [f"/sources/{key}"])

    def test_impl_file_must_be_unique(self) -> None:
        data = base_project(
            [
                {"id": "adc1", "type": "hal.adc", "impl": {"file": "Core/Src/shared_impl.c"}},
                {"id": "adc2", "type": "hal.adc", "impl": {"file": "Core/Src/shared_impl.c"}},
            ]
        )
        errors, _ = self.validate(data, create_app=False)
        self.assertIn("PATH_DUPLICATE", {item["code"] for item in errors})

    def test_app_and_impl_file_must_not_collide(self) -> None:
        data = base_project(
            [{"id": "adc1", "type": "hal.adc", "impl": {"file": "Core/Src/main.c"}}]
        )
        errors, _ = self.validate(data, create_app=False)
        self.assertIn("PATH_DUPLICATE", {item["code"] for item in errors})


    def test_resource_conflict_on_same_peripheral(self) -> None:
        data = base_project(
            [
                {"id": "uart3", "type": "hal.uart", "params": {"bus_id": 3}},
                {"id": "uart_dup", "type": "hal.uart", "params": {"bus_id": 3}},
            ]
        )
        errors, _ = self.validate(data, create_app=False)
        conflicts = [item for item in errors if item["code"] == "RESOURCE_CONFLICT"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["path"], "/components/1/params")
        self.assertIn("uart3", conflicts[0]["message"])

    def test_resource_shared_between_timer_and_pwm(self) -> None:
        data = base_project(
            [
                {"id": "tim2", "type": "hal.timer", "params": {"bus_id": 2}},
                {"id": "pwm2", "type": "hal.pwm", "params": {"bus_id": 2}},
            ]
        )
        self.assertIn("RESOURCE_CONFLICT", self.codes(data))

    def test_resource_conflict_on_same_pin(self) -> None:
        data = base_project(
            [
                {"id": "led1", "type": "hal.gpio", "params": {"port": "A", "pin": 12}},
                {"id": "led2", "type": "hal.gpio", "params": {"port": "A", "pin": 12}},
            ]
        )
        self.assertIn("RESOURCE_CONFLICT", self.codes(data))

    def test_resource_pin_is_case_insensitive(self) -> None:
        data = base_project(
            [
                {"id": "led1", "type": "hal.gpio", "params": {"port": "A", "pin": 12}},
                {"id": "led2", "type": "hal.gpio", "params": {"port": "a", "pin": 12}},
            ]
        )
        self.assertIn("RESOURCE_CONFLICT", self.codes(data))

    def test_same_bus_id_across_different_peripherals_is_fine(self) -> None:
        data = base_project(
            [
                {"id": "uart3", "type": "hal.uart", "params": {"bus_id": 3}},
                {"id": "i2c3", "type": "hal.i2c", "params": {"bus_id": 3}},
            ]
        )
        self.assertEqual(self.codes(data), set())


if __name__ == "__main__":
    unittest.main()
