"""构建诊断解析、doctor 与 build.run 预检。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.build import build_variant_metadata, doctor, inspect_uvprojx, parse_build_diagnostics
from efw_studio.fsutil import ServiceError
from efw_studio.service import Service
from efw_studio.studio import v2_generate

REPO = Path(__file__).resolve().parents[2]


def write_uvprojx(path: Path, *, uac6: bool = True, sources: tuple[str, ...] = ("../generated/efw_app.c", "../generated/efw_slots.c"),
                  includes: str = "../generated;../../efw/include") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    files = "".join(f"<File><FileName>{Path(name).name}</FileName><FilePath>{name}</FilePath></File>" for name in sources)
    path.write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<Project>
  <Targets>
    <Target>
      <TargetName>demo</TargetName>
      <ToolsetName>ARM-ADS</ToolsetName>
      <uAC6>{1 if uac6 else 0}</uAC6>
      <pCCUsed>5060960::V5.06::.\\ARMCC</pCCUsed>
      <TargetOption><TargetCommonOption>
        <Device>STM32F103C8</Device>
        <PackID>Keil.STM32F1xx_DFP.2.4.1</PackID>
      </TargetCommonOption></TargetOption>
      <TargetArmAds><Cads><VariousControls><IncludePath>{includes}</IncludePath></VariousControls></Cads></TargetArmAds>
      <Groups><Group><Files>{files}</Files></Group></Groups>
      <OutputDirectory>Objects\\</OutputDirectory>
      <OutputName>demo</OutputName>
      <CreateHexFile>1</CreateHexFile>
    </Target>
  </Targets>
</Project>
""",
        encoding="utf-8",
    )


def write_v2(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(exist_ok=True)
    (root / "efw.json").write_text(
        json.dumps({
            "version": 2, "name": "build", "tick_ms": 1,
            "platform": {"kind": "host", "profile": "host_default"},
            "components": [{"id": "m", "type": "module", "source_dir": "src"}],
            "links": [],
        }),
        encoding="utf-8",
    )


class BuildVariantMetadataTest(unittest.TestCase):
    def test_empty_variant_preserves_legacy_payload(self) -> None:
        self.assertEqual(build_variant_metadata(None), {})
        self.assertEqual(build_variant_metadata(""), {})

    def test_selected_variant_exposes_schema_choices(self) -> None:
        metadata = build_variant_metadata("lcd_diag")
        self.assertEqual(metadata["variant"], "lcd_diag")
        self.assertEqual(metadata["available_variants"], [
            "release", "lcd_diag", "watchdog_test", "litetune_diag",
        ])


class ParseDiagnosticsTest(unittest.TestCase):
    def test_gcc_cmake_msvc_and_linker(self) -> None:
        root = Path("/project")
        records = parse_build_diagnostics(
            [
                "src/a.c:12:5: error: unknown type",
                "src/a.c:13: warning: unused",
                "CMake Error at generated/CMakeLists.txt:10 (message):",
                "src/b.c(7): error C2065: 'x': undeclared identifier",
                "ld: undefined reference to `foo'",
            ],
            root,
        )
        by_source = {item["source"] for item in records}
        self.assertEqual(by_source, {"compiler", "cmake", "linker"})
        first = next(item for item in records if item["source"] == "compiler")
        self.assertEqual((first["file"], first["line"], first["column"]), ("src/a.c", 12, 5))
        self.assertEqual(first["severity"], "error")
        msvc = next(item for item in records if item["code"] == "C2065")
        self.assertEqual((msvc["file"], msvc["line"]), ("src/b.c", 7))

    def test_windows_path_is_project_relative(self) -> None:
        root = Path("D:/project")
        records = parse_build_diagnostics([r"D:\project\src\a.c:1: error: bad"], root)
        self.assertEqual(records[0]["file"], "src/a.c")


class DoctorTest(unittest.TestCase):
    def test_stm32_import_uses_keil(self) -> None:
        result = doctor(str(REPO / "examples" / "stm32_import_demo"))
        self.assertEqual(result["platform"]["backend"], "keil")
        states = {item["id"]: item["status"] for item in result["checks"]}
        self.assertEqual(states["toolchain.cmake"], "skipped")
        self.assertEqual(states["stm32.keil_project"], "ok")
        self.assertEqual(states["stm32.ioc"], "ok")

    def test_g431_external_project_doctor_skips_generated_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
            (root / "efw.json").write_text(json.dumps({
                "version": 2,
                "name": "g431_external",
                "tick_ms": 1,
                "platform": {
                    "kind": "stm32",
                    "profile": "stm32g431rbtx",
                    "project_dir": ".",
                    "external_project": True,
                },
                "build": {"backend": "g431_gnu_make"},
                "components": [],
                "links": [],
            }), encoding="utf-8")
            with mock.patch("efw_studio.platform.g431.shutil.which", return_value="tool"):
                result = doctor(str(root))
            states = {item["id"]: item["status"] for item in result["checks"]}
            self.assertEqual(states["target.external_project"], "ok")
            self.assertNotIn("generated.lock", states)

        path = REPO / "examples" / "zhixianxunji" / "mishiduobao_f103" / "MDK-ARM" / "mishiduobao_f103.uvprojx"
        info = inspect_uvprojx(path)
        self.assertEqual(info["targets"][0]["name"], "mishiduobao_f103")
        self.assertTrue(info["targets"][0]["uac6"])
        self.assertEqual(info["targets"][0]["pack_id"], "Keil.STM32F1xx_DFP.2.4.1")
        files = {Path(name).name for name in info["targets"][0]["files"]}
        self.assertIn("efw_app.c", files)
        self.assertIn("efw_slots.c", files)
        self.assertNotIn("efw_runtime.c", files)
        self.assertIn("efw_all.c", files)

    def test_keil_doctor_uses_explicit_toolchain_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            write_uvprojx(root / "MDK-ARM" / "demo.uvprojx")
            (root / "board.ioc").write_text("", encoding="utf-8")
            model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
            model["platform"].update({
                "kind": "stm32", "profile": "stm32f103",
                "keil_project": "MDK-ARM/demo.uvprojx", "ioc": "board.ioc",
            })
            model["build"] = {
                "backend": "keil", "compiler_id": "keil_ac6", "configuration": "demo",
                "project_file": "MDK-ARM/demo.uvprojx",
            }
            (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
            uv4 = root / "Keil" / "UV4" / "UV4.exe"
            uv4.parent.mkdir(parents=True)
            uv4.write_text("", encoding="utf-8")
            armclang = root / "Keil" / "ARM" / "ARMCLANG" / "bin" / "armclang.exe"
            armclang.parent.mkdir(parents=True)
            armclang.write_text("", encoding="utf-8")
            packs = root / "Packs"
            (packs / "Keil" / "STM32F1xx_DFP" / "2.4.1").mkdir(parents=True)
            with mock.patch.dict(os.environ, {"EFW_UV4": str(uv4), "EFW_ARMCLANG": str(armclang), "EFW_KEIL_PACKS": str(packs)}):
                result = doctor(str(root))
            states = {item["id"]: item["status"] for item in result["checks"]}
            self.assertEqual(states["stm32.keil_uv4"], "ok")
            self.assertEqual(states["stm32.keil_compiler"], "ok")
            self.assertEqual(states["stm32.keil_target"], "ok")
            self.assertEqual(states["stm32.keil_pack"], "ok")
            self.assertEqual(states["stm32.keil_sources"], "ok")
            self.assertEqual(result["platform"]["target"], "demo")
            self.assertEqual(result["platform"]["compiler"], "keil_ac6")

    def test_keil_doctor_rejects_ac5_and_missing_generated_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            write_uvprojx(root / "MDK-ARM" / "demo.uvprojx", uac6=False, sources=("../generated/efw_runtime.c",), includes="../generated")
            (root / "board.ioc").write_text("", encoding="utf-8")
            model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
            model["platform"].update({"kind": "stm32", "keil_project": "MDK-ARM/demo.uvprojx", "ioc": "board.ioc"})
            model["build"] = {"backend": "keil", "compiler_id": "keil_ac6", "configuration": "demo"}
            (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
            uv4 = root / "UV4.exe"
            uv4.write_text("", encoding="utf-8")
            armclang = root / "armclang.exe"
            armclang.write_text("", encoding="utf-8")
            packs = root / "Packs"
            (packs / "Keil" / "STM32F1xx_DFP" / "2.4.1").mkdir(parents=True)
            with mock.patch.dict(os.environ, {"EFW_UV4": str(uv4), "EFW_ARMCLANG": str(armclang), "EFW_KEIL_PACKS": str(packs)}):
                result = doctor(str(root))
            states = {item["id"]: item["status"] for item in result["checks"]}
            self.assertEqual(states["stm32.keil_compiler"], "error")
            self.assertEqual(states["stm32.keil_sources"], "error")
            self.assertFalse(result["ok"])

    def test_generated_manifest_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            preview = v2_generate.preview(str(root))
            self.assertTrue(preview["ok"], preview["diagnostics"])
            v2_generate.commit(str(root), preview["token"], "doctor-lock-1")
            fresh = doctor(str(root))
            states = {item["id"]: item["status"] for item in fresh["checks"]}
            self.assertEqual(states["generated.lock"], "ok")
            self.assertEqual(states["generated.fingerprint"], "ok")
            self.assertEqual(states["generated.artifacts"], "ok")

            model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
            model["tick_ms"] = 2
            (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
            stale = doctor(str(root))
            states = {item["id"]: item["status"] for item in stale["checks"]}
            self.assertEqual(states["generated.fingerprint"], "error")
            self.assertFalse(stale["ok"])

    def test_host_missing_entry_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "efw.json").write_text(
                json.dumps({"version": 2, "name": "doc", "tick_ms": 1, "platform": {"kind": "host"}, "components": [], "links": []}),
                encoding="utf-8",
            )
            result = doctor(str(root))
            states = {item["id"]: item["status"] for item in result["checks"]}
            self.assertEqual(states["generated.entry"], "error")
            self.assertFalse(result["ok"])


class BuildRunPreflightTest(unittest.TestCase):
    def test_stm32_is_unsupported(self) -> None:
        with mock.patch("efw_studio.platform.providers.shutil.which", return_value="cmake"):
            with self.assertRaises(ServiceError) as raised:
                Service().build_run(str(REPO / "examples" / "stm32_import_demo"))
        self.assertEqual(raised.exception.code, "UNSUPPORTED")

    def test_missing_cmake_is_tooling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            preview = v2_generate.preview(str(root))
            self.assertTrue(preview["ok"], preview["diagnostics"])
            v2_generate.commit(str(root), preview["token"], "missing-cmake-1")
            with mock.patch("efw_studio.platform.providers.shutil.which", return_value=None):
                with self.assertRaises(ServiceError) as raised:
                    Service().build_run(str(root))
        self.assertEqual(raised.exception.code, "TOOLING")

    def test_g431_external_project_build_does_not_require_generated_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
            (root / "efw.json").write_text(json.dumps({
                "version": 2,
                "name": "g431_external",
                "tick_ms": 1,
                "platform": {
                    "kind": "stm32",
                    "profile": "stm32g431rbtx",
                    "project_dir": ".",
                    "external_project": True,
                },
                "build": {"backend": "g431_gnu_make"},
                "components": [],
                "links": [],
            }), encoding="utf-8")
            service = Service()
            process = mock.Mock()
            process.poll.return_value = 0
            with mock.patch("efw_studio.platform.g431.shutil.which", return_value="tool"), \
                 mock.patch.object(service, "_spawn", return_value=process) as spawn, \
                 mock.patch("efw_studio.service.threading.Thread") as thread:
                result = service.build_run(str(root))
            self.assertIn("session", result)
            spawn.assert_called_once()
            self.assertNotIn("flash", spawn.call_args.args[0])
            thread.return_value.start.assert_called_once()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            preview = v2_generate.preview(str(root))
            v2_generate.commit(str(root), preview["token"], "missing-manifest-1")
            lock = root / "efw.lock"
            for content in (None, "{oops", "[]", "{}", '{"version":1,"schema_version":2}'):
                with self.subTest(content=content):
                    if content is None:
                        lock.unlink()
                    else:
                        lock.write_text(content, encoding="utf-8")
                    with mock.patch("efw_studio.service.Service._spawn") as spawn:
                        with self.assertRaises(ServiceError) as raised:
                            Service().build_run(str(root))
                    self.assertEqual(raised.exception.code, "STALE_GENERATED")
                    spawn.assert_not_called()

    def test_second_stage_spawn_failure_emits_terminal_events_and_cleans_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events: list[dict] = []
            service = Service(events.append)
            configure = mock.Mock(stdout=[])
            configure.wait.return_value = 0
            service.build = {"session": "spawn-failure", "proc": configure}
            with mock.patch.object(service, "_spawn", side_effect=OSError("build spawn failed")):
                service._pump(
                    configure,
                    "spawn-failure",
                    ["make", "all"],
                    root,
                    "g431_gnu_make",
                    0.0,
                )
            self.assertEqual([event["event"] for event in events], [
                "build.stage", "build.diagnostics", "build.done",
            ])
            done = events[-1]
            self.assertFalse(done["ok"])
            self.assertNotEqual(done["code"], 0)
            self.assertTrue(any(item["code"] == "SPAWN" for item in done["diagnostics"]))
            self.assertIsNone(service.build)

    def test_g431_variant_build_metadata_and_artifacts_follow_session_snapshot(self) -> None:
        from efw_studio.platform.provenance import sha256_file
        variants = {
            "release": ("build", "efw_g431_cmd_demo", (0, 0, 0), (36864, 8192), ["all"]),
            "lcd_diag": ("build-lcd-diag", "efw_g431_cmd_demo", (1, 0, 0), (36864, 8192), ["all"]),
            "watchdog_test": ("build-watchdog-test", "efw_g431_watchdog_test", (0, 1, 0), (36864, 8192),
                              ["all", "undefined-check", "watchdog-symbol-check"]),
            "litetune_diag": ("build-litetune", "efw_g431_litetune_diag", (0, 0, 1), (65536, 30720),
                              ["all", "undefined-check", "litetune-symbol-check"]),
        }
        for requested in (None, *variants):
            with self.subTest(variant=requested), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                active = requested or "release"
                build, name, flags, limits, targets = variants[active]
                model = {
                    "version": 2, "name": "g431", "tick_ms": 1,
                    "platform": {"kind": "stm32", "profile": "stm32g431rbtx", "project_dir": ".", "external_project": True},
                    "build": {"backend": "g431_gnu_make", "configuration": "flash", "make_args": ["flash", "hash"]},
                    "components": [], "links": [],
                }
                if requested is not None:
                    model["build"]["variant"] = requested
                (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
                (root / "Makefile").write_text("all:\n", encoding="ascii")
                output = root / build
                output.mkdir()
                for extension in ("elf", "bin", "hex", "map"):
                    (output / f"{name}.{extension}").write_bytes(f"{active}-{extension}".encode("ascii"))
                manifest = root / "release.sha256"
                manifest.write_text("".join(
                    f"{sha256_file(output / f'{name}.{extension}')}  {build}/{name}.{extension}\n"
                    for extension in ("elf", "bin", "hex")
                ), encoding="ascii")
                before = manifest.read_bytes()
                events = []
                service = Service(events.append)
                process = mock.Mock(stdout=[])
                process.wait.return_value = 0
                with mock.patch("subprocess.run", side_effect=AssertionError("no hardware commands")) as run, \
                     mock.patch("efw_studio.platform.g431.shutil.which", return_value="tool"), \
                     mock.patch.object(service, "_spawn", return_value=process) as spawn, \
                     mock.patch("efw_studio.service.threading.Thread") as thread:
                    result = service.dispatch("build.run", {"path": str(root)})
                    variables = [f"BUILD={build}", f"PROJECT={name}", f"LCD_DIAG={flags[0]}",
                                 f"WATCHDOG_TEST={flags[1]}", f"LITETUNE_DIAG={flags[2]}",
                                 f"MAX_FLASH_BYTES={limits[0]}", f"MAX_RAM_BYTES={limits[1]}"]
                    self.assertEqual(spawn.call_args.args[0], ["tool", "-C", str(root), "-n", *variables, *targets])
                    self.assertEqual(result["variant"], active)
                    self.assertEqual(result["available_variants"], list(variants))
                    self.assertEqual(events[0]["variant"], active)
                    # A later edit must not change the already-started session.
                    model["build"]["variant"] = "release"
                    (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
                    worker = thread.call_args.kwargs
                    worker["target"](*worker["args"])
                    self.assertEqual(spawn.call_args.args[0], ["tool", "-C", str(root), *variables, *targets])
                    self.assertEqual(spawn.call_count, 2)
                    run.assert_not_called()
                for event in events:
                    if event["event"] not in {"build.start", "build.audit", "build.diagnostics", "build.done"}:
                        continue
                    self.assertEqual(event["variant"], active)
                    self.assertEqual(event["available_variants"], list(variants))
                done = next(event for event in events if event["event"] == "build.done")
                self.assertTrue(done["ok"])
                self.assertEqual(done["audit"]["status"], "verified" if active == "release" else "candidate")
                self.assertEqual(done["release_eligible"], active == "release")
                self.assertEqual([item["paths"] for item in done["artifacts"]], [
                    [f"{build}/{name}.{extension}"] for extension in ("elf", "bin", "hex", "map")
                ])
                self.assertEqual(done["artifacts"][0]["metadata"]["sha256"], sha256_file(output / f"{name}.elf"))
                self.assertEqual(manifest.read_bytes(), before)

    def test_invalid_g431_variant_never_spawns(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "efw.json").write_text(json.dumps({
                "version": 2, "platform": {"kind": "stm32", "profile": "stm32g431rbtx", "external_project": True},
                "build": {"backend": "g431_gnu_make", "variant": "BUILD=escape"},
            }), encoding="utf-8")
            with mock.patch.object(Service, "_spawn") as spawn:
                with self.assertRaises(ServiceError) as raised:
                    Service().build_run(str(root))
                self.assertEqual(raised.exception.code, "VARIANT")
                spawn.assert_not_called()

    def test_invalid_current_model_never_spawns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            preview = v2_generate.preview(str(root))
            v2_generate.commit(str(root), preview["token"], "invalid-build-1")
            original = json.loads((root / "efw.json").read_text(encoding="utf-8"))
            for change in ({"tick_ms": "unfinished"}, {"components": [*original["components"], {"id": "topic", "type": "event.topic"}]}):
                with self.subTest(change=change):
                    (root / "efw.json").write_text(json.dumps({**original, **change}), encoding="utf-8")
                    with mock.patch("efw_studio.service.Service._spawn") as spawn:
                        with self.assertRaises(ServiceError) as raised:
                            Service().build_run(str(root))
                    self.assertEqual(raised.exception.code, "BAD_MODEL")
                    spawn.assert_not_called()

    def test_null_fingerprint_never_spawns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            preview = v2_generate.preview(str(root))
            v2_generate.commit(str(root), preview["token"], "null-fingerprint-1")
            with mock.patch("efw_studio.service.studio_v2.blueprint_check", return_value={"ok": True, "input_fingerprint": None}), \
                    mock.patch("efw_studio.service.Service._spawn") as spawn:
                with self.assertRaises(ServiceError) as raised:
                    Service().build_run(str(root))
            self.assertEqual(raised.exception.code, "STALE_GENERATED")
            spawn.assert_not_called()

    def test_stale_generated_is_rejected_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            preview = v2_generate.preview(str(root))
            self.assertTrue(preview["ok"], preview["diagnostics"])
            v2_generate.commit(str(root), preview["token"], "stale-build-1")
            model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
            model["tick_ms"] = 2
            (root / "efw.json").write_text(json.dumps(model), encoding="utf-8")
            with mock.patch("efw_studio.service.Service._spawn") as spawn:
                with self.assertRaises(ServiceError) as raised:
                    Service().build_run(str(root))
            self.assertEqual(raised.exception.code, "STALE_GENERATED")
            self.assertEqual(spawn.call_count, 0)

    def test_modified_generated_artifact_is_rejected_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_v2(root)
            preview = v2_generate.preview(str(root))
            self.assertTrue(preview["ok"], preview["diagnostics"])
            v2_generate.commit(str(root), preview["token"], "changed-artifact-1")
            target = root / "generated" / "efw_app.c"
            target.write_text(target.read_text(encoding="utf-8") + "\n/* changed */\n", encoding="utf-8")
            with mock.patch("efw_studio.service.Service._spawn") as spawn:
                with self.assertRaises(ServiceError) as raised:
                    Service().build_run(str(root))
            self.assertEqual(raised.exception.code, "STALE_GENERATED")
            spawn.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "efw.json").write_text(
                json.dumps({"version": 2, "name": "build", "tick_ms": 1, "platform": {"kind": "host"}, "components": [], "links": []}),
                encoding="utf-8",
            )
            with self.assertRaises(ServiceError) as raised:
                Service().build_run(str(root))
        self.assertEqual(raised.exception.code, "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
