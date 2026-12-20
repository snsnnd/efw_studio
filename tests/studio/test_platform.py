"""目标平台 profile/backend 解析与兼容性边界。"""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from efw_studio.platform import (
    HOST_TARGET,
    STM32_TARGET,
    Stm32ImporterProvider,
    build_provider,
    provider_metadata,
    parse_ioc,
    resolve_target,
    target_diagnostics,
)


class TargetResolutionTest(unittest.TestCase):
    def test_host_default_resolves_host_cmake(self) -> None:
        result = resolve_target({
            "version": 2,
            "platform": {"kind": "host", "profile": "host_default"},
        })
        self.assertTrue(result.ok)
        self.assertIs(result.target, HOST_TARGET)
        self.assertEqual(result.backend, "host_cmake")
        self.assertTrue(result.target.supports("build"))

    def test_stm32_default_resolves_keil_without_claiming_build_support(self) -> None:
        result = resolve_target({
            "version": 2,
            "platform": {"kind": "stm32", "profile": "stm32_default"},
        })
        self.assertTrue(result.ok)
        self.assertIs(result.target, STM32_TARGET)
        self.assertEqual(result.backend, "keil")
        self.assertTrue(result.target.supports("doctor"))
        self.assertFalse(result.target.supports("build"))

    def test_invalid_kind_backend_combination_is_explicit(self) -> None:
        model = {
            "version": 2,
            "platform": {"kind": "host", "profile": "host_default"},
            "build": {"backend": "keil"},
        }
        result = resolve_target(model)
        self.assertFalse(result.ok)
        self.assertIn("不支持", result.reason)
        self.assertEqual([item.reason for item in target_diagnostics(model)], ["target-unsupported"])

    def test_unknown_profile_does_not_silently_fall_back(self) -> None:
        model = {"version": 2, "platform": {"kind": "host", "profile": "host_future"}}
        result = resolve_target(model)
        self.assertFalse(result.ok)
        self.assertIn("未知目标 profile", result.reason)
        self.assertEqual(len(target_diagnostics(model)), 1)

    def test_host_build_provider_owns_generated_preflight(self) -> None:
        provider = build_provider(HOST_TARGET)
        self.assertIsNotNone(provider)
        with TemporaryDirectory() as directory:
            report = provider.preflight(Path(directory), {"version": 2})
        self.assertFalse(report.ok)
        self.assertEqual(report.status, "missing-artifact")
        self.assertEqual(report.error_code, "NOT_FOUND")

        host = provider_metadata(HOST_TARGET)
        stm32 = provider_metadata(STM32_TARGET)
        self.assertEqual(host["build"]["status"], "implemented")
        self.assertEqual(host["build"]["operations"], ["build", "run"])
        self.assertEqual(stm32["build"]["status"], "external")
        self.assertEqual(stm32["build"]["operations"], [])
        self.assertEqual(stm32["flash"]["status"], "deferred")
    def test_cubemx_peripherals_are_indexed_without_initialization(self) -> None:
        manifest = parse_ioc(
            """USART1.BaudRate=115200
USART1.Mode=MODE_TX_RX
PA9.Signal=USART1_TX
PA10.Signal=USART1_RX
SPI1.Mode=MASTER
PB3.Signal=SPI1_SCK
PB4.Signal=SPI1_MISO
PB5.Signal=SPI1_MOSI
ADC1.Resolution=ADC_RESOLUTION_12B
PB14.Signal=ADC1_IN5
TIM6.Prescaler=79
TIM6.Period=999
""",
            source="board.ioc",
        )
        by_kind = {(item.kind, item.id): item for item in manifest.resources}
        uart = by_kind[("uart", "usart1")]
        self.assertEqual(uart.properties["BaudRate"], "115200")
        self.assertEqual(uart.properties["pin_tx"], "PA9")
        self.assertEqual(uart.properties["pin_rx"], "PA10")
        self.assertEqual(by_kind[("spi", "spi1")].properties["pin_sck"], "PB3")
        self.assertEqual(by_kind[("adc", "adc1")].properties["pin_in5"], "PB14")
        self.assertEqual(by_kind[("timer", "tim6")].properties["Period"], "999")
        self.assertFalse(any(item.kind == "gpio" for item in manifest.resources))

    def test_cubemx_ioc_becomes_read_only_resource_manifest(self) -> None:
        manifest = parse_ioc(
            """# CubeMX\nPA2.Signal=GPIO_Input\nPA2.GPIO_Label=USER_BUTTON\nPA2.GPIO_PuPd=GPIO_PULLUP\nPA3.Signal=GPIO_Output\nPA3.GPIO_Label=LED\n""",
            source="board.ioc",
        )
        self.assertEqual(manifest.status, "available")
        self.assertEqual([item.id for item in manifest.resources], ["user_button", "led"])
        button = manifest.resources[0]
        self.assertEqual(button.kind, "gpio_input")
        self.assertEqual(button.physical_name, "PA2")
        self.assertEqual(button.properties["GPIO_PuPd"], "GPIO_PULLUP")
        self.assertEqual(button.configured_by, "cubemx")

    def test_g431_provider_metadata_is_available_through_legacy_api(self) -> None:
        from efw_studio.platform import G431_TARGET
        metadata = provider_metadata(G431_TARGET)
        self.assertEqual(metadata["build"]["status"], "implemented")
        self.assertEqual(metadata["flash"]["status"], "implemented")
        self.assertEqual(metadata["debug"]["status"], "implemented")

        provider = Stm32ImporterProvider()
        root = Path(__file__).resolve().parents[2] / "examples" / "stm32_import_demo"
        manifest = root / "efw.json"
        before = manifest.read_bytes() if manifest.exists() else None
        self.assertTrue(provider.probe(root))
        inspection = provider.inspect(root)
        self.assertEqual(inspection.provider, "stm32_cube_keil")
        self.assertEqual(inspection.model["platform"]["kind"], "stm32")
        self.assertEqual(manifest.read_bytes() if manifest.exists() else None, before)


if __name__ == "__main__":
    unittest.main()
