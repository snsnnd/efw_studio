"""构建诊断解析、doctor 与 build.run 预检。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.build import doctor, inspect_uvprojx, parse_build_diagnostics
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

    def test_inspect_real_f103_uvprojx(self) -> None:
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
        with mock.patch("efw_studio.service.shutil.which", return_value="cmake"):
            with self.assertRaises(ServiceError) as raised:
                Service().build_run(str(REPO / "examples" / "stm32_import_demo"))
        self.assertEqual(raised.exception.code, "UNSUPPORTED")

    def test_missing_cmake_is_tooling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "efw.json").write_text(
                json.dumps({"version": 2, "name": "build", "tick_ms": 1, "platform": {"kind": "host"}, "components": [], "links": []}),
                encoding="utf-8",
            )
            generated = root / "generated"
            generated.mkdir()
            for name in ("CMakeLists.txt", "efw_app.c", "efw_slots.c", "efw_generated.h", "efw_slots.h"):
                (generated / name).write_text("", encoding="utf-8")
            with mock.patch("efw_studio.service.shutil.which", return_value=None):
                with self.assertRaises(ServiceError) as raised:
                    Service().build_run(str(root))
        self.assertEqual(raised.exception.code, "TOOLING")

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

    def test_missing_generated_entry_is_not_found(self) -> None:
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
