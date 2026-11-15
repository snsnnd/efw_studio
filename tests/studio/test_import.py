import json
import unittest
from pathlib import Path
from unittest import mock

from tests.studio.test_cli import CliCase

IOC = """#MicroXplorer Configuration settings - do not modify
Mcu.Name={mcu}
Mcu.Family=STM32F1
ProjectManager.DeviceId={mcu}
ProjectManager.ProjectName={name}
MxCube.Version=6.11.0
ProjectManager.TargetToolchain=MDK-ARM V5
Mcu.IP0=USART3
Mcu.IP1=TIM3
Mcu.IP2=NVIC
Mcu.Pin0=PB10
Mcu.Pin1=PB11
Mcu.Pin2=PA12
PB10.Signal=USART3_TX
PB11.Signal=USART3_RX
PA12.GPIO_Label=LED1
PA12.Signal=GPIO_Output
"""

_MANY_PINS = [
    "PA0", "PA1", "PA2", "PA3", "PA4", "PA5", "PA6", "PA7",
    "PA8", "PA9", "PA10", "PA11", "PA12", "PA15", "PB0", "PB1", "PB3", "PB4",
]

UVPROJX = """<?xml version="1.0" encoding="UTF-8"?>
<Project>
  <Targets>
    <Target>
      <TargetName>{name}</TargetName>
      <TargetOption>
        <TargetCommonOption>
          <Device>{device}</Device>
        </TargetCommonOption>
      </TargetOption>
    </Target>
  </Targets>
</Project>
"""


class ImportTest(CliCase):
    def make_cube(self, mcu: str = "STM32F103C8Tx", name: str = "DemoCar") -> None:
        (self.root / "Core" / "Src").mkdir(parents=True)
        (self.root / "Core" / "Inc").mkdir()
        (self.root / "Core" / "Src" / "main.c").write_text(
            "int main(void)\n{\n  return 0;\n}\n", encoding="utf-8"
        )
        (self.root / f"{name}.ioc").write_text(
            IOC.format(mcu=mcu, name=name), encoding="utf-8"
        )
        (self.root / "MDK-ARM").mkdir()
        (self.root / "MDK-ARM" / f"{name}.uvprojx").write_text(
            UVPROJX.format(name=name, device=mcu[:-2]), encoding="utf-8"
        )

    def test_import_creates_project_from_ioc(self) -> None:
        self.make_cube()
        code, out, err = self.run_cli("import")
        self.assertEqual(code, 0)
        self.assertIn("已导入工程 democar", out)
        self.assertIn("efw_platform_host_init", out)
        self.assertIn("efw_platform_host_init", err)  # 回退提示
        self.assertIn("已配置引脚：3 个", out)
        data = self.project()
        self.assertEqual(data["schema"], 1)
        self.assertEqual(data["name"], "democar")
        self.assertEqual(data["target"]["mcu"], "stm32f103c8")
        self.assertEqual(data["target"]["core"], "cortex-m3")
        self.assertEqual(data["target"]["toolchain"], "arm-none-eabi")
        self.assertEqual(data["target"]["flash_kb"], 64)
        self.assertEqual(data["target"]["ram_kb"], 20)
        self.assertEqual(data["sources"]["app"], "Core/Src/main.c")
        self.assertEqual(data["sources"]["include_dirs"], ["Core/Inc"])
        self.assertEqual(
            data["components"],
            [
                {"id": "tim3", "type": "hal.timer", "params": {"bus_id": 3}},
                {"id": "uart3", "type": "hal.uart", "params": {"bus_id": 3}},
                {"id": "led1", "type": "hal.gpio", "params": {"port": "A", "pin": 12}},
            ],
        )
        self.assertNotIn("capacity", data)
        self.assertIn("已映射组件：tim3(timer)、uart3(uart)；GPIO 1 个", out)
        self.assertIn("efw gen", out)

        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 0, out)

    def test_import_detects_stm32_platform_init(self) -> None:
        self.make_cube()
        (self.root / "Core" / "Src" / "efw_stm32_platform.c").write_text(
            "efw_status_t efw_platform_stm32_init(void)\n{\n  return EFW_OK;\n}\n",
            encoding="utf-8",
        )
        code, _, _ = self.run_cli("import")
        self.assertEqual(code, 0)
        sources = self.project()["sources"]
        self.assertEqual(sources["platform_init"], "efw_platform_stm32_init")
        self.assertEqual(sources["platform_header"], "efw_stm32_platform.h")

    def test_import_refuses_existing_project(self) -> None:
        self.make_cube()
        self.assertEqual(self.run_cli("import")[0], 0)
        code, out, _ = self.run_cli("import")
        self.assertEqual(code, 1)
        self.assertIn("已存在 efw.project.json", out)

    def test_import_requires_capacity_for_unknown_mcu(self) -> None:
        self.make_cube(mcu="STM32F103ZFTx")
        code, out, _ = self.run_cli("import")
        self.assertEqual(code, 1)
        self.assertIn("Flash/RAM", out)

        code, _, _ = self.run_cli("import", "--flash", "768", "--ram", "96")
        self.assertEqual(code, 0)
        self.assertEqual(self.project()["target"]["flash_kb"], 768)

    def test_import_parses_cubemx_variant_range(self) -> None:
        self.make_cube(mcu="STM32F103C(8-B)Tx")
        code, out, _ = self.run_cli("import")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.project()["target"]["mcu"], "stm32f103c8")

    def test_import_json_payload(self) -> None:
        self.make_cube()
        code, out, _ = self.run_cli("import", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["target"]["mcu"], "stm32f103c8")
        self.assertTrue(payload["warnings"])
        hardware = payload["data"]["hardware"]
        self.assertIn({"id": "USART3", "kind": "uart"}, hardware["peripherals"])
        self.assertIn({"id": "TIM3", "kind": "timer"}, hardware["peripherals"])
        self.assertNotIn("NVIC", [item["id"] for item in hardware["peripherals"]])
        self.assertIn(
            {"pin": "PA12", "signal": "GPIO_Output", "label": "LED1"},
            hardware["pins"],
        )
        self.assertEqual(
            [item["id"] for item in payload["data"]["components"]],
            ["tim3", "uart3", "led1"],
        )


    def test_import_maps_pwm_and_reports_unmapped_peripheral(self) -> None:
        self.make_cube()
        (self.root / "DemoCar.ioc").write_text(
            IOC.format(mcu="STM32F103C8Tx", name="DemoCar")
            + "TIM3.Channel-PWM Generation3 CH3=TIM_CHANNEL_3\nMcu.IP3=CAN1\n",
            encoding="utf-8",
        )
        code, out, err = self.run_cli("import")
        self.assertEqual(code, 0, out)
        components = self.project()["components"]
        self.assertIn(
            {"id": "pwm3", "type": "hal.pwm", "params": {"bus_id": 3}}, components
        )
        self.assertNotIn("tim3", [item["id"] for item in components])
        self.assertIn("CAN1", err)  # 未映射外设走 stderr 提示

    def test_import_records_gpio_pin_only(self) -> None:
        self.make_cube()
        (self.root / "DemoCar.ioc").write_text(
            IOC.format(mcu="STM32F103C8Tx", name="DemoCar")
            + "Mcu.Pin3=PB1\nPB1.Signal=GPIO_Input\nPB1.GPIO_Label=KEY1\n"
            + "Mcu.Pin4=PA4\nPA4.Signal=GPIO_Analog\nPA4.GPIO_Label=SENSE\n"
            + "Mcu.Pin5=PA2\nPA2.Signal=GPIO_Input\nPA2.GPIO_PuPd=GPIO_PULLUP\nPA2.GPIO_Label=KEY_UP\n",
            encoding="utf-8",
        )
        code, out, _ = self.run_cli("import")
        self.assertEqual(code, 0, out)
        params = {
            item["id"]: item["params"]
            for item in self.project()["components"]
            if item["type"] == "hal.gpio"
        }
        # 方向/上下拉由 CubeMX 负责，组件只声明引脚
        self.assertEqual(params["key1"], {"port": "B", "pin": 1})
        self.assertEqual(params["sense"], {"port": "A", "pin": 4})
        self.assertEqual(params["key_up"], {"port": "A", "pin": 2})

        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 0, out)
        self.assertIn("0 条提示", out)  # port=A 是默认值，但由 import 显式写入，不应提示

    def test_import_bumps_hal_capacity_and_dedupes_labels(self) -> None:
        self.make_cube()
        pins = "".join(f"Mcu.Pin{index}={pin}\n" for index, pin in enumerate(_MANY_PINS))
        signals = "".join(
            f"{pin}.GPIO_Label=LED1\n{pin}.Signal=GPIO_Output\n" for pin in _MANY_PINS
        )
        (self.root / "DemoCar.ioc").write_text(
            IOC.format(mcu="STM32F103C8Tx", name="DemoCar") + pins + signals,
            encoding="utf-8",
        )
        code, out, err = self.run_cli("import")
        self.assertEqual(code, 0, out)
        data = self.project()
        self.assertEqual(data["capacity"], {"hals": 24})
        ids = [item["id"] for item in data["components"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("led1", ids)
        self.assertIn("led1_2", ids)
        self.assertIn("已提升容量：hals=24", out)

        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 0, out)

    def test_import_falls_back_to_absolute_path_across_drives(self) -> None:
        self.make_cube()
        with mock.patch(
            "efw_studio.studio.model.os.path.relpath",
            side_effect=ValueError("path is on mount 'D:', start on mount 'C:'"),
        ):
            code, out, _ = self.run_cli("import")
        self.assertEqual(code, 0, out)
        self.assertTrue(Path(self.project()["efw"]["path"]).is_absolute())

        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 0, out)

    def _move_led_to(self, pin: str) -> None:
        path = self.root / "DemoCar.ioc"
        text = path.read_text(encoding="utf-8")
        text = text.replace("Mcu.Pin2=PA12", f"Mcu.Pin2={pin}")
        text = text.replace("PA12.Signal", f"{pin}.Signal").replace("PA12.GPIO_Label", f"{pin}.GPIO_Label")
        path.write_text(text, encoding="utf-8")

    def test_import_sync_updates_moved_pin(self) -> None:
        self.make_cube()
        self.assertEqual(self.run_cli("import")[0], 0)
        self._move_led_to("PB5")

        code, out, _ = self.run_cli("import", "--sync")
        self.assertEqual(code, 0, out)
        self.assertIn("1 处变更", out)
        self.assertIn("led1 PA12 → PB5", out)
        params = next(item["params"] for item in self.project()["components"] if item["id"] == "led1")
        self.assertEqual(params, {"port": "B", "pin": 5})

        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 0, out)
        self.assertIn("0 条提示", out)

    def test_import_sync_adds_new_label_and_is_idempotent(self) -> None:
        self.make_cube()
        self.assertEqual(self.run_cli("import")[0], 0)
        path = self.root / "DemoCar.ioc"
        path.write_text(
            path.read_text(encoding="utf-8")
            + "Mcu.Pin3=PA5\nPA5.Signal=GPIO_Output\nPA5.GPIO_Label=LED2\n",
            encoding="utf-8",
        )

        code, out, _ = self.run_cli("import", "--sync")
        self.assertEqual(code, 0, out)
        self.assertIn("led2 PA5", out)
        ids = [item["id"] for item in self.project()["components"]]
        self.assertIn("led2", ids)

        code, out, _ = self.run_cli("import", "--sync")
        self.assertEqual(code, 0, out)
        self.assertIn("无变更", out)

    def test_import_sync_keeps_component_whose_label_vanished(self) -> None:
        self.make_cube()
        self.assertEqual(self.run_cli("import")[0], 0)
        path = self.root / "DemoCar.ioc"
        path.write_text(
            path.read_text(encoding="utf-8").replace("PA12.GPIO_Label=LED1\n", ""),
            encoding="utf-8",
        )

        code, out, err = self.run_cli("import", "--sync")
        self.assertEqual(code, 0, out)
        self.assertIn("无变更", out)
        self.assertIn("找不到对应 GPIO_Label", err)
        ids = [item["id"] for item in self.project()["components"]]
        self.assertIn("led1", ids)  # 不擅自删除用户组件

    def test_check_reports_hardware_drift(self) -> None:
        self.make_cube()
        self.assertEqual(self.run_cli("import")[0], 0)
        self._move_led_to("PB5")

        code, out, err = self.run_cli("check")
        self.assertEqual(code, 0, out)  # 漂移只是提示，不阻断
        self.assertIn("HARDWARE_DRIFT", err)
        self.assertIn("PB5", err)

        self.assertEqual(self.run_cli("import", "--sync")[0], 0)
        code, out, err = self.run_cli("check")
        self.assertEqual(code, 0, out)
        self.assertIn("0 条提示", out)
        self.assertNotIn("HARDWARE_DRIFT", err)

    def test_import_sync_requires_project(self) -> None:
        self.make_cube()
        code, out, _ = self.run_cli("import", "--sync")
        self.assertEqual(code, 1)
        self.assertIn("efw.project.json", out)


if __name__ == "__main__":
    unittest.main()
