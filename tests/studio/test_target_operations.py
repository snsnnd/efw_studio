from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.service import Service
from efw_studio.fsutil import ServiceError
from efw_studio.platform.hardware import CommandPlan, PyOcdFlashProvider
from efw_studio.platform.providers import ProviderReport
from efw_studio.platform.provenance import sha256_file


# Independent expectations for the provider's public model choices and outputs.
VARIANT_OUTPUTS = {
    "release": ("build", "efw_g431_cmd_demo"),
    "lcd_diag": ("build-lcd-diag", "efw_g431_cmd_demo"),
    "watchdog_test": ("build-watchdog-test", "efw_g431_watchdog_test"),
    "litetune_diag": ("build-litetune", "efw_g431_litetune_diag"),
}
PROJECT = "examples/stm32_g431_cmd_demo"


class PyOcdTargetIdentityTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.image = self.root / "image.bin"
        self.image.write_bytes(b"host-test-image")
        self.provider = PyOcdFlashProvider()
        executable = mock.patch.object(self.provider, "_executable", return_value="pyocd")
        executable.start()
        self.addCleanup(executable.stop)
        subprocess = mock.patch(
            "efw_studio.platform.hardware.subprocess.run",
            side_effect=AssertionError("Unexpected hardware command in a host test"),
        )
        self.run = subprocess.start()
        self.addCleanup(subprocess.stop)

    def test_g431_device_aliases_produce_canonical_target_without_running_tools(self) -> None:
        for device in ("STM32G431R(6-8-B)Tx", "STM32G431RBT6", "stm32g431rbtx", " STM32G431RBTX "):
            with self.subTest(device=device):
                model = {"platform": {"profile": "stm32g431rbtx", "device": device}}
                plan = self.provider.plan(self.root, model, self.image)
                self.assertIsInstance(plan, CommandPlan)
                assert isinstance(plan, CommandPlan)
                self.assertEqual(plan.argv, ("pyocd", "load", "-t", "stm32g431rbtx", str(self.image.resolve())))
                self.assertTrue(plan.destructive)
        self.run.assert_not_called()

    def test_explicit_profile_and_matching_target_declarations_are_supported(self) -> None:
        for platform in (
            {"profile": "stm32g431rbtx"},
            {"profile": "stm32g431rbtx", "device": "STM32G431R(6-8-B)Tx", "target": "stm32g431rbtx"},
            {"target": "stm32g431rbtx"},
        ):
            with self.subTest(platform=platform):
                plan = self.provider.plan(self.root, {"platform": platform}, self.image)
                self.assertIsInstance(plan, CommandPlan)
                assert isinstance(plan, CommandPlan)
                self.assertEqual(plan.argv[3], "stm32g431rbtx")
        self.run.assert_not_called()

    def test_invalid_or_conflicting_identities_block_before_any_command(self) -> None:
        for platform in (
            {},
            {"profile": "stm32g431rbtx", "device": "unknown"},
            {"profile": "stm32g431rbtx", "device": "STM32G474RETx"},
            {"profile": "stm32g431rbtx", "device": "stm32g431r8tx"},
            {"profile": "stm32g431rbtx", "device": "stm32g431cbtx"},
            {"profile": "stm32g431rbtx", "device": "stm32g431rbtx", "target": "nrf52840"},
            {"profile": "stm32g431rbtx", "device": "STM32G431R(6-8-B)Tx-extra"},
            {"profile": "stm32g431rbtx", "device": ""},
            {"profile": "stm32g431rbtx", "device": 431},
            {"profile": "nrf52_board", "device": "STM32G431RBT6"},
            {"profile": "stm32f103rc", "device": "STM32G431R(6-8-B)Tx"},
            {"profile": "unknown_profile", "target": "stm32g431rbtx"},
            {"device": "STM32G431R(6-8-B)Tx"},
            {"target": "--target=nrf52840"},
            {"device": "nrf52840", "target": "nrf52832"},
        ):
            for operation in ("probe", "preflight", "plan"):
                with self.subTest(platform=platform, operation=operation):
                    args = (self.root, {"platform": platform})
                    if operation != "probe":
                        args += (self.image,)
                    report = getattr(self.provider, operation)(*args)
                    self.assertIsInstance(report, ProviderReport)
                    assert isinstance(report, ProviderReport)
                    self.assertFalse(report.ok)
                    self.assertEqual(report.error_code, "TARGET")
        self.run.assert_not_called()

    def test_other_explicit_canonical_targets_are_not_replaced_with_g431(self) -> None:
        for platform in (
            {"profile": "nrf52_board", "device": "nrf52840"},
            {"target": "stm32f103rc"},
            {"device": "max32660", "target": "max32660"},
        ):
            with self.subTest(platform=platform):
                plan = self.provider.plan(self.root, {"platform": platform}, self.image)
                self.assertIsInstance(plan, CommandPlan)
                assert isinstance(plan, CommandPlan)
                self.assertEqual(plan.argv[3], platform.get("device", platform.get("target")))
        self.run.assert_not_called()

    def test_discovery_fails_closed_for_missing_ambiguous_or_invalid_probes(self) -> None:
        for output, returncode in (
            (json.dumps({"probes": []}), 0),
            (json.dumps({"probes": [{"unique_id": "a"}, {"unique_id": "b"}]}), 0),
            (json.dumps({"probes": [{}]}), 0),
            (json.dumps({"probes": [{"unique_id": ""}]}), 0),
            (json.dumps({"probes": [None]}), 0),
            (json.dumps({"probes": {}}), 0),
            (json.dumps({"probes": [{"unique_id": "a"}]}), 1),
            ("No available debug probes", 0),
            ("", 0),
            ("not json", 0),
            ("null", 0),
        ):
            with self.subTest(output=output, returncode=returncode):
                self.run.reset_mock()
                self.run.side_effect = None
                self.run.return_value = mock.Mock(returncode=returncode, stdout=output)
                report = self.provider.preflight(
                    self.root, {"platform": {"profile": "stm32g431rbtx"}}, self.image,
                )
                self.assertFalse(report.ok)
                self.assertEqual(report.error_code, "DEVICE")
                self.run.assert_called_once()
                self.assertEqual(self.run.call_args.args[0], ["pyocd", "list", "-p"])

    def test_probe_table_output_from_current_pyocd_is_parsed(self) -> None:
        table = """  #   Probe/Board                Unique ID   Target
-----------------------------------------------------
  0   CMSIS-DAP GD 4T DAPLINK    ARM         n/a
"""
        self.run.side_effect = None
        self.run.reset_mock()
        self.run.return_value = mock.Mock(returncode=0, stdout=table)
        report = self.provider.preflight(
            self.root, {"platform": {"profile": "stm32g431rbtx"}}, self.image,
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.data["probe_id"], "ARM")
        self.assertEqual(self.run.call_args.args[0], ["pyocd", "list", "-p"])

    def test_single_identified_probe_passes_preflight_without_loading(self) -> None:
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0, stdout=json.dumps({"probes": [{"unique_id": "probe-a"}]}))
        model = {"platform": {"profile": "stm32g431rbtx", "device": "STM32G431R(6-8-B)Tx"}}
        report = self.provider.preflight(self.root, model, self.image)
        self.assertTrue(report.ok)
        self.assertEqual(report.data["probe_id"], "probe-a")
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], ["pyocd", "list", "-p"])


class TargetOperationServiceTest(unittest.TestCase):
    def _project(self, root: Path, *, device: str = "stm32g431rbtx", variant: str | None = None) -> None:
        (root / "examples" / "stm32_g431_cmd_demo" / "build").mkdir(parents=True)
        (root / "efw.json").write_text(json.dumps({
            "version": 2,
            "name": "g431",
            "tick_ms": 1,
            "platform": {"kind": "stm32", "profile": "stm32g431rbtx", "device": device},
            "build": {"backend": "g431_gnu_make"},
            "components": [],
            "links": [],
        }), encoding="utf-8")
        build = root / "examples" / "stm32_g431_cmd_demo" / "build"
        (build / "efw_g431_cmd_demo.bin").write_bytes(b"candidate-bin")
        (build / "efw_g431_cmd_demo.hex").write_text(":00000001FF\n", encoding="ascii")
        (build / "efw_g431_cmd_demo.elf").write_bytes(b"candidate-elf")
        target = root / "examples" / "stm32_g431_cmd_demo"
        (target / "release.sha256").write_text("\n".join(
            f"{sha256_file(build / name)}  build/{name}"
            for name in ("efw_g431_cmd_demo.elf", "efw_g431_cmd_demo.bin", "efw_g431_cmd_demo.hex")
        ) + "\n", encoding="ascii")
        if variant is not None:
            model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
            model["build"]["variant"] = variant
            (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
            directory, name = VARIANT_OUTPUTS[variant]
            output = target / directory
            output.mkdir(exist_ok=True)
            for extension in ("elf", "bin", "hex", "map"):
                artifact = output / f"{name}.{extension}"
                if not artifact.exists():
                    artifact.write_bytes(f"{variant}-{extension}".encode("ascii"))

    def test_flash_plan_is_blocked_without_probe_and_never_loads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            service = Service()
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value="pyocd"), mock.patch(
                "efw_studio.platform.hardware.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="No available debug probes"),
            ) as run:
                result = service.dispatch("target.flash.plan", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                })
            self.assertFalse(result["ok"])
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["error_code"], "DEVICE")
            self.assertNotIn("plan", result)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][1:], ["list", "-p"])

    def test_cubemx_flash_plan_uses_canonical_target_and_never_loads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root, device="STM32G431R(6-8-B)Tx")
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value="pyocd"), mock.patch(
                "efw_studio.platform.hardware.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout=json.dumps({"probes": [{"unique_id": "probe-a"}]})),
            ) as run:
                result = Service().dispatch("target.flash.plan", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                })
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["plan"]["argv"][1:6], ["load", "-t", "stm32g431rbtx", "-u", "probe-a"])
            self.assertEqual(result["plan"]["probe_id"], "probe-a")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][1:], ["list", "-p"])

    def test_authorized_flash_executes_only_probe_bound_plan(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value="pyocd"), mock.patch(
                "efw_studio.platform.hardware.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout=json.dumps({"probes": [{"unique_id": "probe-a"}]})),
            ), mock.patch(
                "efw_studio.platform.hardware.PyOcdFlashProvider.execute",
                return_value=ProviderReport(True, "passed", "pyocd", "mocked flash"),
            ) as execute:
                result = Service().dispatch("target.flash", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                    "allow_destructive": True,
                    "reason": "authorized integration test",
                })
            self.assertTrue(result["ok"], result)
            plan = execute.call_args.args[0]
            self.assertEqual(plan.probe_id, "probe-a")
            self.assertEqual(plan.argv[4:6], ("-u", "probe-a"))

        for device in ("unknown", "stm32g474retx", "stm32g431r8tx"):
            with self.subTest(device=device), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self._project(root, device=device)
                with mock.patch("efw_studio.platform.hardware.subprocess.run") as run:
                    result = Service().dispatch("target.flash.plan", {
                        "path": str(root),
                        "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                    })
                self.assertFalse(result["ok"])
                self.assertEqual(result["error_code"], "TARGET")
                self.assertNotIn("plan", result)
                run.assert_not_called()

    def test_explicit_invalid_profile_or_backend_fails_before_hardware(self) -> None:
        for platform in (
            {"kind": "stm32", "profile": "unknown_profile"},
            {"kind": "stm32", "profile": "stm32_default"},
        ):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self._project(root)
                model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
                model["platform"].update(platform)
                (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
                with mock.patch("efw_studio.platform.hardware.subprocess.run") as run:
                    for method in ("target.inspect", "target.flash.plan", "target.debug.plan"):
                        with self.subTest(method=method), self.assertRaises(ServiceError) as raised:
                            Service().dispatch(method, {"path": str(root)})
                        self.assertEqual(raised.exception.code, "UNSUPPORTED")
                    run.assert_not_called()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value="pyocd"), mock.patch(
                "efw_studio.platform.hardware.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout=json.dumps({"probes": [{"unique_id": "a"}, {"unique_id": "b"}]})),
            ) as run:
                result = Service().dispatch("target.flash.plan", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                })
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "DEVICE")
            self.assertNotIn("plan", result)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][1:], ["list", "-p"])

    def test_flash_requires_authorization_before_device_probe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            service = Service()
            with mock.patch("efw_studio.platform.hardware.subprocess.run") as run:
                result = service.dispatch("target.flash", {
                    "path": str(root),
                    "allow_destructive": False,
                    "reason": "",
                })
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "AUTHORIZATION")
            run.assert_not_called()

    def test_authorized_flash_still_stops_at_missing_probe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            service = Service()
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value="pyocd"), mock.patch(
                "efw_studio.platform.hardware.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="No available debug probes"),
            ) as run:
                result = service.dispatch("target.flash", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                    "allow_destructive": True,
                    "reason": "authorized test image",
                })
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "DEVICE")
            self.assertEqual(run.call_count, 1)

    def test_flash_manifest_mismatch_blocks_before_probe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            (root / "examples" / "stm32_g431_cmd_demo" / "build" / "efw_g431_cmd_demo.bin").write_bytes(b"changed-candidate")
            service = Service()
            with mock.patch("efw_studio.platform.hardware.subprocess.run") as run:
                result = service.dispatch("target.flash.plan", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                })
            self.assertFalse(result["ok"])
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["error_code"], "MANIFEST")
            run.assert_not_called()

    def test_candidate_flash_plan_requires_explicit_acknowledgement(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            (root / "examples" / "stm32_g431_cmd_demo" / "build" / "efw_g431_cmd_demo.bin").write_bytes(b"changed-candidate")
            service = Service()
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value="pyocd"), mock.patch(
                "efw_studio.platform.hardware.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="No available debug probes"),
            ) as run:
                result = service.dispatch("target.flash.plan", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.bin",
                    "allow_unmanifested": True,
                    "reason": "reviewed candidate test",
                })
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "DEVICE")
            self.assertEqual(run.call_count, 1)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            service = Service()
            def which(name: str):
                return "arm-none-eabi-gdb" if name.startswith("arm-none-eabi-gdb") else None
            with mock.patch("efw_studio.platform.hardware.shutil.which", side_effect=which):
                result = service.dispatch("target.debug.plan", {
                    "path": str(root),
                    "artifact": "examples/stm32_g431_cmd_demo/build/efw_g431_cmd_demo.elf",
                })
            self.assertTrue(result["ok"], result)
            self.assertFalse(result["plan"]["destructive"])
            self.assertEqual(result["plan"]["argv"][0], "arm-none-eabi-gdb")

    def test_model_variants_drive_inspect_debug_and_cli_metadata(self) -> None:
        from efw_studio.cli import main
        ready = ProviderReport(True, "ready", "host-test", "mocked discovery")
        for variant in (None, *VARIANT_OUTPUTS):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self._project(root, variant=variant)
                active = variant or "release"
                build, name = VARIANT_OUTPUTS[active]
                prefix = f"{PROJECT}/{build}/{name}"
                manifest = root / PROJECT / "release.sha256"
                before = manifest.read_bytes()
                with mock.patch("subprocess.run", side_effect=AssertionError("no hardware commands")) as run, \
                     mock.patch("efw_studio.platform.hardware.PyOcdFlashProvider.probe", return_value=ready), \
                     mock.patch("efw_studio.platform.hardware.GdbDebugProvider.probe", return_value=ready), \
                     mock.patch("efw_studio.platform.g431.shutil.which", return_value="tool"):
                    inspect = Service().dispatch("target.inspect", {"path": str(root)})
                    self.assertTrue(inspect["ok"], inspect)
                    self.assertEqual(inspect["variant"], active)
                    self.assertEqual(inspect["available_variants"], list(VARIANT_OUTPUTS))
                    self.assertEqual([item["paths"] for item in inspect["artifacts"]], [
                        [f"{prefix}.{extension}"] for extension in ("elf", "bin", "hex", "map")
                    ])
                    self.assertEqual(inspect["build"]["provenance"]["data"]["variant"], active)
                    self.assertEqual(inspect["artifacts"][0]["metadata"]["sha256"], sha256_file(root / f"{prefix}.elf"))
                    # Debug only plans GDB; candidate acknowledgement remains a flash gate.
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        code = main(["target", "debug-plan", str(root), "--json"])
                    debug = json.loads(output.getvalue())
                    self.assertEqual(code, 0, debug)
                    self.assertEqual(debug["variant"], active)
                    self.assertEqual(debug["available_variants"], list(VARIANT_OUTPUTS))
                    self.assertEqual(debug["plan"]["argv"][-1], str((root / f"{prefix}.elf").resolve()))
                    self.assertFalse(debug["plan"]["destructive"])
                    run.assert_not_called()
                self.assertEqual(manifest.read_bytes(), before)

    def test_diagnostic_flash_plans_require_candidate_acknowledgement(self) -> None:
        from efw_studio.cli import main
        ready = ProviderReport(True, "ready", "pyocd", "mocked preflight", data={"probe_id": "probe-a"})
        for variant, (build, name) in VARIANT_OUTPUTS.items():
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self._project(root, variant=variant)
                manifest = root / PROJECT / "release.sha256"
                before = manifest.read_bytes()
                params = {"path": str(root), "artifact": f"{PROJECT}/{build}/{name}.bin"}
                with mock.patch("subprocess.run", side_effect=AssertionError("no hardware commands")) as run, \
                     mock.patch("efw_studio.platform.hardware.PyOcdFlashProvider.preflight", return_value=ready) as preflight, \
                     mock.patch("efw_studio.platform.g431.shutil.which", return_value="tool"):
                    if variant != "release":
                        for acknowledgement in ({}, {"allow_unmanifested": True}, {"reason": "reviewed"},
                                                {"allow_unmanifested": True, "reason": "  "}):
                            blocked = Service().dispatch("target.flash.plan", {**params, **acknowledgement})
                            self.assertFalse(blocked["ok"], blocked)
                            self.assertEqual(blocked["data"]["status"], "candidate")
                            self.assertFalse(blocked["data"]["data"]["release_eligible"])
                        preflight.assert_not_called()
                    arguments = ["target", "flash-plan", str(root), "--artifact", params["artifact"],
                                 "--reason", "reviewed diagnostic", "--json"]
                    if variant != "release":
                        arguments.append("--allow-unmanifested")
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        code = main(arguments)
                    result = json.loads(output.getvalue())
                    self.assertEqual(code, 0, result)
                    self.assertTrue(result["ok"], result)
                    self.assertEqual(result["variant"], variant)
                    self.assertEqual(result["available_variants"], list(VARIANT_OUTPUTS))
                    self.assertEqual(result["artifact"]["paths"], [params["artifact"]])
                    self.assertEqual(result["plan"]["argv"][-1], str((root / params["artifact"]).resolve()))
                    self.assertEqual(result["candidate_acknowledged"], variant != "release")
                    self.assertEqual(result["release_gate"]["data"]["release_eligible"], variant == "release")
                    preflight.assert_called_once()
                    run.assert_not_called()
                self.assertEqual(manifest.read_bytes(), before)

    def test_diagnostic_flash_still_requires_separate_destructive_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root, variant="watchdog_test")
            params = {"path": str(root), "artifact": f"{PROJECT}/build-watchdog-test/efw_g431_watchdog_test.bin",
                      "reason": "reviewed watchdog candidate"}
            with mock.patch("subprocess.run", side_effect=AssertionError("no hardware commands")) as run, \
                 mock.patch("efw_studio.platform.hardware.PyOcdFlashProvider.preflight", return_value=ProviderReport(True, "ready", "pyocd", "mocked", data={"probe_id": "probe-a"})) as preflight, \
                 mock.patch("efw_studio.platform.hardware.PyOcdFlashProvider.execute", return_value=ProviderReport(True, "passed", "pyocd", "mocked")) as execute, \
                 mock.patch("efw_studio.platform.g431.shutil.which", return_value="tool"):
                unauthorized = Service().dispatch("target.flash", {**params, "allow_unmanifested": True, "allow_destructive": False})
                self.assertEqual(unauthorized["error_code"], "AUTHORIZATION")
                unacknowledged = Service().dispatch("target.flash", {**params, "allow_destructive": True})
                self.assertFalse(unacknowledged["ok"])
                preflight.assert_not_called()
                execute.assert_not_called()
                authorized = Service().dispatch("target.flash", {
                    **params, "allow_unmanifested": True, "allow_destructive": True,
                })
                self.assertTrue(authorized["ok"], authorized)
                execute.assert_called_once()
                self.assertTrue(execute.call_args.args[1].allow_destructive)
                self.assertEqual(execute.call_args.args[1].reason, params["reason"])
                run.assert_not_called()

    def test_selected_variant_never_falls_back_to_release_or_hidden_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root, variant="litetune_diag")
            with mock.patch("subprocess.run", side_effect=AssertionError("no hardware commands")) as run:
                for method, extension in (("target.flash.plan", "bin"), ("target.debug.plan", "elf")):
                    for artifact in (f"{PROJECT}/build/efw_g431_cmd_demo.{extension}",
                                     f"{PROJECT}/build-litetune/nested/efw_g431_litetune_diag.{extension}",
                                     f"../hidden.{extension}", str(root / f"hidden.{extension}")):
                        result = Service().dispatch(method, {"path": str(root), "artifact": artifact})
                        self.assertFalse(result["ok"], result)
                        self.assertNotIn("plan", result)
                # Even with release ELF present, a missing selected ELF is blocked.
                (root / PROJECT / "build-litetune/efw_g431_litetune_diag.elf").unlink()
                debug = Service().dispatch("target.debug.plan", {"path": str(root)})
                self.assertFalse(debug["ok"])
                run.assert_not_called()

    def test_missing_manifest_is_not_overridden_for_any_variant(self) -> None:
        for variant, (build, name) in VARIANT_OUTPUTS.items():
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self._project(root, variant=variant)
                manifest = root / PROJECT / "release.sha256"
                manifest.unlink()
                with mock.patch("subprocess.run", side_effect=AssertionError("no hardware commands")) as run:
                    result = Service().dispatch("target.flash.plan", {
                        "path": str(root), "artifact": f"{PROJECT}/{build}/{name}.bin",
                        "allow_unmanifested": True, "reason": "cannot override missing manifest",
                    })
                    self.assertFalse(result["ok"], result)
                    self.assertEqual(result["data"]["status"], "missing-manifest")
                    self.assertFalse(manifest.exists())
                    run.assert_not_called()

    def test_invalid_model_variant_inspect_and_plans_never_probe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
            model["build"]["variant"] = "release;flash"
            (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
            with mock.patch("subprocess.run", side_effect=AssertionError("no hardware commands")) as run:
                inspect = Service().dispatch("target.inspect", {"path": str(root)})
                self.assertFalse(inspect["ok"])
                self.assertEqual(inspect["build"]["status"], "invalid-variant")
                self.assertEqual(inspect["artifacts"], [])
                for method in ("target.flash.plan", "target.debug.plan"):
                    result = Service().dispatch(method, {"path": str(root)})
                    self.assertFalse(result["ok"], result)
                    self.assertNotIn("plan", result)
                run.assert_not_called()

    def test_inspect_reports_provider_states_without_building(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            service = Service()
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value=None):
                result = service.dispatch("target.inspect", {"path": str(root)})
            self.assertTrue(result["ok"])
            self.assertEqual(result["backend"], "g431_gnu_make")
            self.assertEqual(result["flash"]["status"], "tooling-missing")
            self.assertEqual(result["debug"]["status"], "tooling-missing")
            self.assertTrue(result["artifacts"])
    def test_cli_target_inspect_uses_service_and_json_output(self) -> None:
        from efw_studio.cli import main
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._project(root)
            output = io.StringIO()
            with mock.patch("efw_studio.platform.hardware.shutil.which", return_value=None), contextlib.redirect_stdout(output):
                code = main(["target", "inspect", str(root), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(output.getvalue())
            self.assertEqual(payload["backend"], "g431_gnu_make")
            self.assertEqual(payload["flash"]["status"], "tooling-missing")


if __name__ == "__main__":
    unittest.main()
