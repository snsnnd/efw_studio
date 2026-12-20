"""Host-only contracts for allowlisted G431 build variants; no tools are run."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator

from efw_studio.platform.g431 import G431MakeBuildProvider
from efw_studio.platform.providers import BuildPlan
from efw_studio.platform.provenance import sha256_file


REPO = Path(__file__).resolve().parents[2]
PROJECT = "examples/stm32_g431_cmd_demo"
# Independent expectations, not values copied from the provider at runtime.
VARIANTS = {
    "release": (
        "build", "efw_g431_cmd_demo", (0, 0, 0), (36864, 8192), ("all",),
    ),
    "lcd_diag": (
        "build-lcd-diag", "efw_g431_cmd_demo", (1, 0, 0), (36864, 8192), ("all",),
    ),
    "watchdog_test": (
        "build-watchdog-test", "efw_g431_watchdog_test", (0, 1, 0), (36864, 8192),
        ("all", "undefined-check", "watchdog-symbol-check"),
    ),
    "litetune_diag": (
        "build-litetune", "efw_g431_litetune_diag", (0, 0, 1), (65536, 30720),
        ("all", "undefined-check", "litetune-symbol-check"),
    ),
}


def model(variant: str) -> dict:
    return {"build": {"variant": variant}}


class G431VariantTest(unittest.TestCase):
    def setUp(self) -> None:
        self.provider = G431MakeBuildProvider()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / PROJECT
        (self.project / "Core" / "Src").mkdir(parents=True)
        (self.project / "Makefile").write_text("all:\n", encoding="ascii")
        (self.project / "Core" / "Src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="ascii")
        # A provider may discover executable paths, but must never execute them.
        patches = (
            mock.patch("subprocess.run", side_effect=AssertionError("no tool execution")),
            mock.patch.object(G431MakeBuildProvider, "_make", return_value="make"),
            mock.patch.object(Path, "rglob", side_effect=AssertionError("no recursive glob")),
        )
        self.run = patches[0].start()
        self.addCleanup(patches[0].stop)
        for patch in patches[1:]:
            patch.start()
            self.addCleanup(patch.stop)

    def write_outputs(self, variant: str) -> list[Path]:
        build, project, _flags, _limits, _targets = VARIANTS[variant]
        output = self.project / build
        output.mkdir(exist_ok=True)
        paths = [output / f"{project}.{extension}" for extension in ("elf", "bin", "hex", "map")]
        for path in paths:
            path.write_bytes(f"{variant}-{path.suffix}".encode("ascii"))
        return paths

    def write_manifest(self, paths: list[Path]) -> Path:
        manifest = self.project / "release.sha256"
        manifest.write_text("".join(
            f"{sha256_file(path)}  {path.relative_to(self.project).as_posix()}\n"
            for path in paths if path.suffix != ".map"
        ), encoding="ascii")
        return manifest

    def test_all_plans_have_exact_fixed_arguments_and_artifacts(self) -> None:
        for variant, (build, project, flags, limits, targets) in VARIANTS.items():
            with self.subTest(variant=variant):
                plan = self.provider.plan(self.root, model(variant), Path("efw"))
                variables = (
                    f"BUILD={build}", f"PROJECT={project}",
                    f"LCD_DIAG={flags[0]}", f"WATCHDOG_TEST={flags[1]}", f"LITETUNE_DIAG={flags[2]}",
                    f"MAX_FLASH_BYTES={limits[0]}", f"MAX_RAM_BYTES={limits[1]}",
                )
                self.assertEqual(plan.configure, ("make", "-C", str(self.project), "-n", *variables, *targets))
                self.assertEqual(plan.build, ("make", "-C", str(self.project), *variables, *targets))
                self.assertEqual(plan.variant, variant)
                self.assertEqual(plan.as_dict()["variant"], variant)
                self.assertEqual([item.paths for item in plan.artifacts], [
                    (f"{PROJECT}/{build}/{project}.{extension}",) for extension in ("elf", "bin", "hex", "map")
                ])
                self.assertEqual([item.role for item in plan.artifacts], ["debug", "flash", "flash", "report"])
                self.assertNotIn("flash", plan.build)
                self.assertNotIn("hash", plan.build)
                self.assertNotIn("hash-check", plan.build)
        self.run.assert_not_called()

    def test_omitted_variant_is_release_and_legacy_build_plan_serialization_is_unchanged(self) -> None:
        release = self.provider.plan(self.root, model("release"), Path("efw"))
        for legacy in ({}, {"build": {}}, {"build": {"configuration": "default"}}):
            self.assertEqual(self.provider.plan(self.root, legacy, Path("efw")), release)
        self.assertEqual(BuildPlan(("configure",), ("build",)).as_dict(), {
            "configure": ["configure"], "build": ["build"], "artifacts": [],
        })

    def test_local_and_declared_project_directories_have_correct_paths(self) -> None:
        for variant, (build, project, _flags, _limits, _targets) in VARIANTS.items():
            with self.subTest(variant=variant):
                local_model = {**model(variant), "platform": {"project_dir": "."}}
                local = self.provider.plan(self.project, local_model, Path("efw"))
                self.assertEqual(local.build[2], str(self.project))
                self.assertEqual(local.artifacts[0].paths, (f"{build}/{project}.elf",))
                auto = self.provider.plan(self.project, model(variant), Path("efw"))
                self.assertEqual(auto, local)
                declared = self.provider.plan(self.root, {
                    **model(variant), "platform": {"project_dir": PROJECT},
                }, Path("efw"))
                self.assertEqual(declared, self.provider.plan(self.root, model(variant), Path("efw")))

    def test_invalid_variants_are_rejected_before_tool_or_file_checks(self) -> None:
        for value in ("", "RELEASE", "release ", "diag", "../build", "release;flash", "BUILD=other", None, 1, [], {}):
            with self.subTest(value=value), mock.patch.object(G431MakeBuildProvider, "_make") as make:
                invalid = {"build": {"variant": value}}
                with self.assertRaises(ValueError):
                    self.provider.plan(self.root, invalid, Path("efw"))
                with self.assertRaises(ValueError):
                    self.provider.discover_artifacts(self.root, invalid)
                for report in (
                    self.provider.preflight(self.root, invalid),
                    self.provider.audit(self.root, invalid),
                    self.provider.release_gate(self.root, invalid, self.root / "firmware.bin"),
                ):
                    self.assertFalse(report.ok)
                    self.assertEqual(report.status, "invalid-variant")
                    self.assertEqual(report.error_code, "VARIANT")
                    self.assertFalse(report.data["release_eligible"])
                make.assert_not_called()

    def test_arbitrary_build_fields_cannot_change_the_plan(self) -> None:
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                untrusted = model(variant)
                untrusted["build"].update({
                    "BUILD": "../escape", "PROJECT": "pwned", "target": "flash",
                    "make_args": ["flash", "-f", "evil.mk"], "args": ["clean"],
                    "defines": {"LCD_DIAG": "1", "WATCHDOG_TEST": "1", "LITETUNE_DIAG": "1"},
                    "configuration": "flash", "project_file": "evil.mk",
                })
                self.assertEqual(
                    self.provider.plan(self.root, untrusted, Path("efw")),
                    self.provider.plan(self.root, model(variant), Path("efw")),
                )

    def test_preflight_reports_selected_variant_without_building(self) -> None:
        with mock.patch("efw_studio.platform.g431.shutil.which", return_value="tool"):
            for variant in VARIANTS:
                with self.subTest(variant=variant):
                    report = self.provider.preflight(self.root, model(variant))
                    self.assertTrue(report.ok)
                    self.assertEqual(report.data["variant"], variant)
        self.run.assert_not_called()

    def test_discovery_hashes_only_exact_selected_paths(self) -> None:
        for variant in VARIANTS:
            self.write_outputs(variant)
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                discovered = self.provider.discover_artifacts(self.root, model(variant))
                for artifact in discovered:
                    path = self.root / artifact.paths[0]
                    self.assertEqual(artifact.metadata, {"size": path.stat().st_size, "sha256": sha256_file(path)})
        selected = self.write_outputs("watchdog_test")[1]
        selected.unlink()
        # Neither a release BIN nor a same-named nested BIN is a fallback.
        shadow = selected.parent / "nested" / selected.name
        shadow.parent.mkdir()
        shadow.write_bytes(b"not-the-declared-artifact")
        discovered = self.provider.discover_artifacts(self.root, model("watchdog_test"))
        self.assertEqual(discovered[1].metadata, {})

    def test_release_verification_and_candidate_behavior_are_preserved(self) -> None:
        outputs = self.write_outputs("release")
        manifest = self.write_manifest(outputs)
        before = manifest.read_bytes()
        report = self.provider.audit(self.root, {})
        self.assertTrue(report.ok)
        self.assertEqual(report.status, "verified")
        self.assertTrue(report.data["release_eligible"])
        self.assertEqual(report.data["variant"], "release")
        self.assertTrue(self.provider.release_gate(self.root, {}, outputs[1]).ok)
        self.assertFalse(self.provider.release_gate(self.root, {}, self.root / "other.bin").ok)
        fingerprint = report.data["source_fingerprint_sha256"]
        outputs[1].write_bytes(b"modified candidate")
        candidate = self.provider.audit(self.root, {})
        self.assertEqual(candidate.status, "candidate")
        self.assertFalse(candidate.ok)
        self.assertFalse(candidate.data["release_eligible"])
        self.assertFalse(candidate.data["protected_manifest_match"])
        self.assertEqual(candidate.data["source_fingerprint_sha256"], fingerprint)
        self.assertEqual(manifest.read_bytes(), before)

    def test_diagnostics_remain_candidates_even_when_manifest_matches(self) -> None:
        for variant in ("lcd_diag", "watchdog_test", "litetune_diag"):
            with self.subTest(variant=variant):
                outputs = self.write_outputs(variant)
                manifest = self.write_manifest(outputs)
                before = manifest.read_bytes()
                report = self.provider.audit(self.root, model(variant))
                self.assertFalse(report.ok)
                self.assertEqual(report.status, "candidate")
                self.assertFalse(report.data["release_eligible"])
                self.assertTrue(report.data["protected_manifest_match"])
                self.assertTrue(all(item["result"] == "match" for item in report.data["manifest_comparison"]))
                self.assertEqual(report.data["variant"], variant)
                gate = self.provider.release_gate(self.root, model(variant), outputs[1])
                self.assertFalse(gate.ok)
                self.assertEqual(gate.status, "candidate")
                self.assertEqual(manifest.read_bytes(), before)

    def test_diagnostics_compare_selected_outputs_not_release_outputs(self) -> None:
        self.write_manifest(self.write_outputs("release"))
        for variant in ("lcd_diag", "watchdog_test", "litetune_diag"):
            with self.subTest(variant=variant):
                self.write_outputs(variant)
                report = self.provider.audit(self.root, model(variant))
                self.assertEqual(report.status, "candidate")
                self.assertFalse(report.data["protected_manifest_match"])
                expected = self.provider.plan(self.root, model(variant), Path("efw")).artifacts[:3]
                self.assertEqual([item["path"] for item in report.data["artifacts"]], [item.paths[0] for item in expected])

    def test_missing_manifest_stays_blocked_for_every_variant(self) -> None:
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                outputs = self.write_outputs(variant)
                for report in (
                    self.provider.audit(self.root, model(variant)),
                    self.provider.release_gate(self.root, model(variant), outputs[1]),
                ):
                    self.assertFalse(report.ok)
                    self.assertEqual(report.status, "missing-manifest")
                    self.assertEqual(report.error_code, "MANIFEST")
                    self.assertFalse(report.data["release_eligible"])
                    self.assertEqual(report.data["variant"], variant)
                self.assertFalse((self.project / "release.sha256").exists())

    def test_invalid_manifest_stays_blocked_and_unchanged(self) -> None:
        manifest = self.project / "release.sha256"
        manifest.write_text("invalid manifest\n", encoding="ascii")
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                self.write_outputs(variant)
                report = self.provider.audit(self.root, model(variant))
                self.assertFalse(report.ok)
                self.assertEqual(report.status, "audit-failed")
                self.assertFalse(report.data["release_eligible"])
        self.assertEqual(manifest.read_text(encoding="ascii"), "invalid manifest\n")

    def test_missing_selected_artifact_is_blocked_even_if_release_exists(self) -> None:
        self.write_manifest(self.write_outputs("release"))
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                outputs = self.write_outputs(variant)
                outputs[1].unlink()
                report = self.provider.audit(self.root, model(variant))
                self.assertFalse(report.ok)
                self.assertEqual(report.status, "missing-artifact")
                self.assertFalse(report.data["release_eligible"])
                self.assertEqual(report.error_code, "ARTIFACT")


class BuildVariantSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        schema = json.loads((REPO / "schemas" / "blueprint-v2.schema.json").read_text(encoding="utf-8"))
        cls.validator = Draft202012Validator(schema)
        cls.base = {
            "version": 2, "name": "g431", "tick_ms": 1,
            "platform": {"kind": "stm32", "profile": "stm32g431rbtx"},
            "build": {"backend": "g431_gnu_make", "compiler_id": "arm_gnu", "configuration": "default"},
            "components": [], "links": [],
        }

    def test_variant_is_optional_and_allowlisted(self) -> None:
        self.assertEqual(list(self.validator.iter_errors(self.base)), [])
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                document = copy.deepcopy(self.base)
                document["build"]["variant"] = variant
                self.assertEqual(list(self.validator.iter_errors(document)), [])

    def test_unknown_variants_and_arbitrary_make_arguments_are_rejected(self) -> None:
        for variant in ("", "diag", "release;flash", "../build", None, 1, [], {}):
            with self.subTest(variant=variant):
                document = copy.deepcopy(self.base)
                document["build"]["variant"] = variant
                self.assertTrue(list(self.validator.iter_errors(document)))
        document = copy.deepcopy(self.base)
        document["build"]["make_args"] = ["flash"]
        self.assertTrue(list(self.validator.iter_errors(document)))


if __name__ == "__main__":
    unittest.main()
