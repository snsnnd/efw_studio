from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.platform import (
    BackendRegistry,
    NullResourceProvider,
    TargetBackend,
    TargetProfile,
)
from efw_studio.platform.providers import BuildPlan, ProviderReport
from efw_studio.platform.hardware import GdbDebugProvider, HardwareAuthorization, PyOcdFlashProvider, validate_artifact


class FakeBuildProvider:
    id = "esp_idf"
    status = "implemented"
    operations = frozenset({"build", "run"})

    def supports(self, operation: str) -> bool:
        return operation in self.operations

    def preflight(self, root: Path, model: dict) -> ProviderReport:
        return ProviderReport(True, "ready", self.id)

    def plan(self, root: Path, model: dict, runtime_root: Path) -> BuildPlan:
        return BuildPlan(("true",), ("true",))


class BackendRegistryTest(unittest.TestCase):
    def test_g431_backend_declares_safe_make_and_firmware_artifacts(self) -> None:
        from efw_studio.platform import backend_registry

        backend = backend_registry().resolve({"platform": {"kind": "stm32", "profile": "stm32g431rbtx"}})
        self.assertIsNotNone(backend)
        assert backend is not None
        self.assertEqual(backend.backend_id, "g431_gnu_make")
        plan = backend.build.plan(Path(__file__).resolve().parents[2], {"platform": {}}, Path("efw"))
        self.assertEqual(Path(plan.build[0]).name, "make")
        self.assertEqual(plan.build[1], "-C")
        self.assertTrue(plan.build[2].replace("\\", "/").endswith("/examples/stm32_g431_cmd_demo"))
        self.assertNotIn("flash", plan.build)
        self.assertEqual({item.format for item in plan.artifacts}, {"elf", "bin", "hex", "map"})
        discovered = backend.build.discover_artifacts(Path(__file__).resolve().parents[2], {"platform": {}})
        self.assertEqual(set(discovered[0].metadata), {"size", "sha256"})
        profile = TargetProfile(
            id="esp32_default",
            kind="esp32",
            default_backend="esp_idf",
            backends=frozenset({"esp_idf"}),
            operations=frozenset({"check", "build", "run"}),
        )
        backend = TargetBackend(
            profile=profile,
            backend_id="esp_idf",
            toolchain=None,
            build=FakeBuildProvider(),
            resources=NullResourceProvider(),
            flash=None,
            debug=None,
        )
        registry = BackendRegistry((backend,))
        resolved = registry.resolve({"platform": {"kind": "esp32", "profile": "esp32_default"}})
        self.assertIs(resolved, backend)
        self.assertTrue(resolved.supports("build"))
        self.assertEqual(resolved.provider_metadata()["build"]["id"], "esp_idf")
        report = resolved.capability_report().as_dict()
        self.assertEqual(report["target_id"], "esp32_default")
        self.assertTrue(any(item["operation"] == "build" and item["supported"] for item in report["operations"]))

    def test_unknown_backend_does_not_fall_back(self) -> None:
        profile = TargetProfile(
            id="esp32_default",
            kind="esp32",
            default_backend="esp_idf",
            backends=frozenset({"esp_idf"}),
        )
        backend = TargetBackend(profile, "esp_idf", None, FakeBuildProvider(), NullResourceProvider(), None, None)
        registry = BackendRegistry((backend,))
        self.assertIsNone(registry.resolve({
            "platform": {"kind": "esp32", "profile": "esp32_default"},
            "build": {"backend": "host_cmake"},
        }))

    def test_legacy_model_without_profile_resolves_default_backend(self) -> None:
        profile = TargetProfile(
            id="esp32_default",
            kind="esp32",
            default_backend="esp_idf",
            backends=frozenset({"esp_idf"}),
        )
        backend = TargetBackend(profile, "esp_idf", None, FakeBuildProvider(), NullResourceProvider(), None, None)
        registry = BackendRegistry((backend,))
        resolved = registry.resolve_for_model({"platform": {"kind": "esp32"}})
        self.assertIs(resolved, backend)
        self.assertIsNone(registry.resolve_for_model({"platform": {"kind": "unknown"}}))


class HostBackendOwnsBuildEntryTest(unittest.TestCase):
    def test_artifact_ref_exposes_firmware_roles_without_breaking_old_fields(self) -> None:
        from efw_studio.platform.providers import ArtifactRef

        artifact = ArtifactRef(
            name="firmware",
            kind="bin",
            paths=("build/firmware.bin",),
            format="bin",
            role="flash",
            metadata={"sha256": "abc", "size": 12},
        )
        self.assertEqual(artifact.as_dict()["kind"], "bin")
        self.assertEqual(artifact.as_dict()["format"], "bin")
        self.assertEqual(artifact.as_dict()["role"], "flash")

    def test_host_build_provider_generates_cmake_entry(self) -> None:
        from efw_studio.compiler.api import BuildInputs
        from efw_studio.platform.providers import HostCMakeBuildProvider

        inputs = BuildInputs(
            project_name="demo",
            platform_kind="host",
            backend="host_cmake",
            configuration="Release",
            tick_ms=1,
        )
        artifacts, diagnostics = HostCMakeBuildProvider().generated_artifacts(inputs)
        self.assertEqual(diagnostics, ())
        self.assertEqual(
            [item.name for item in artifacts],
            ["generated/efw_host_main.c", "generated/CMakeLists.txt"],
        )

    def test_external_build_provider_has_no_generated_entry(self) -> None:
        from efw_studio.platform.providers import KeilExternalBuildProvider

        self.assertFalse(hasattr(KeilExternalBuildProvider(), "generated_artifacts"))


class HardwareProviderTest(unittest.TestCase):
    def test_artifact_validation_reports_hash_and_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "image.bin"
            artifact.write_bytes(b"efw")
            report = validate_artifact(artifact, root=root, formats=("bin",))
            self.assertIsNotNone(report)
            assert report is not None
            self.assertTrue(report.ok)
            self.assertEqual(report.data["size"], 3)
            self.assertEqual(len(str(report.data["sha256"])), 64)

    def test_artifact_validation_blocks_escape_and_wrong_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root.parent / f"{root.name}-outside.elf"
            outside.write_bytes(b"x")
            try:
                escaped = validate_artifact(outside, root=root, formats=("elf",))
                self.assertIsNotNone(escaped)
                assert escaped is not None
                self.assertFalse(escaped.ok)
                self.assertEqual(escaped.error_code, "PATH")
                wrong = root / "image.txt"
                wrong.write_text("x", encoding="utf-8")
                report = validate_artifact(wrong, root=root, formats=("bin",))
                self.assertIsNotNone(report)
                assert report is not None
                self.assertEqual(report.error_code, "FORMAT")
            finally:
                outside.unlink(missing_ok=True)

    def test_pyocd_preflight_does_not_accept_missing_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "image.bin"
            image.write_bytes(b"image")
            provider = PyOcdFlashProvider()
            with mock.patch.object(provider, "_executable", return_value="pyocd"), mock.patch(
                "efw_studio.platform.hardware.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="No available debug probes"),
            ):
                report = provider.preflight(root, {"platform": {"device": "stm32g431rbtx"}}, image)
            self.assertFalse(report.ok)
            self.assertEqual(report.status, "blocked")

    def test_gdb_plan_rejects_artifact_outside_project(self) -> None:
        provider = GdbDebugProvider()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root.parent / f"{root.name}-debug.elf"
            outside.write_bytes(b"elf")
            try:
                with mock.patch.object(provider, "_executable", create=True, return_value="arm-none-eabi-gdb"):
                    # GdbDebugProvider discovers the executable through shutil.which.
                    with mock.patch("efw_studio.platform.hardware.shutil.which", return_value="arm-none-eabi-gdb"):
                        report = provider.plan(root, {}, outside)
                self.assertIsInstance(report, ProviderReport)
                assert isinstance(report, ProviderReport)
                self.assertEqual(report.error_code, "PATH")
            finally:
                outside.unlink(missing_ok=True)

        provider = PyOcdFlashProvider()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "image.bin"
            image.write_bytes(b"image")
            with mock.patch.object(provider, "_executable", return_value="pyocd"):
                plan = provider.plan(root, {"platform": {"device": "stm32g431rbtx"}}, image)
            self.assertNotIsInstance(plan, ProviderReport)
            assert not isinstance(plan, ProviderReport)
            report = provider.execute(plan, HardwareAuthorization(False, ""))
            self.assertFalse(report.ok)
            self.assertEqual(report.error_code, "AUTHORIZATION")

            report = provider.execute(plan, HardwareAuthorization(True, "authorized test"))
            self.assertFalse(report.ok)
            self.assertEqual(report.error_code, "DEVICE")


if __name__ == "__main__":
    unittest.main()
