"""源码快照正反例：路径边界、编码、置信度与 EFW0212。"""
from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from efw_studio.compiler.api import SourceFile
from efw_studio.compiler.canonical import sha256_hex
from efw_studio.source.snapshot import (
    MAX_FILE_BYTES,
    FieldFact,
    FunctionFact,
    RecordFact,
    build_index,
    read_source_files,
)

REPO = Path(__file__).resolve().parents[2]
BUILD_HASH = "build-hash"


def read(root: Path, paths: list[str]):
    return read_source_files(root, paths)


class ReadSourceFilesTest(unittest.TestCase):
    def test_reads_files_with_stable_sha256_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "b.c").write_text("int b(void) { return 2; }\n", encoding="utf-8")
            (root / "a.c").write_text("int a(void) { return 1; }\n", encoding="utf-8")
            files, diagnostics = read(root, ["b.c", "a.c", "b.c"])
            self.assertEqual(diagnostics, ())
            self.assertEqual([item.path for item in files], ["a.c", "b.c"])
            self.assertEqual(
                files[0].sha256,
                sha256_hex((root / "a.c").read_bytes()),
            )

    def test_rejects_absolute_and_parent_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files, diagnostics = read(root, [str(root / "a.c"), "../outside.c", ""])
            self.assertEqual(files, ())
            self.assertEqual(
                sorted(item.reason for item in diagnostics),
                ["path-invalid", "path-invalid", "path-invalid"],
            )

    def test_reports_missing_and_non_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "latin1.c").write_bytes(b"int x;\n\xff\xfe\n")
            files, diagnostics = read(root, ["latin1.c", "missing.c"])
            self.assertEqual(files, ())
            self.assertEqual(
                sorted(item.reason for item in diagnostics),
                ["source-missing", "source-not-utf8"],
            )

    def test_diagnostics_use_project_relative_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "latin1.c").write_bytes(b"int x;\n\xff\xfe\n")
            _, diagnostics = read(root, ["latin1.c", "missing.c"])
            self.assertEqual(
                sorted(item.location.file for item in diagnostics),
                ["latin1.c", "missing.c"],
            )

    def test_rejects_oversized_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.c").write_bytes(b"x" * (MAX_FILE_BYTES + 1))
            files, diagnostics = read(root, ["big.c"])
            self.assertEqual(files, ())
            self.assertEqual([item.reason for item in diagnostics], ["source-too-large"])


class BuildIndexTest(unittest.TestCase):
    def test_verified_facts_are_indexed_and_discovery_is_not(self) -> None:
        source = SourceFile(path="app/sensor.c", sha256="a" * 64, content="...")
        verified = FunctionFact(
            name="read_sensor", path="app/sensor.c", line=3, return_type="void", params=("f32 *",), confidence="verified"
        )
        discovery = FunctionFact(
            name="read_sensor", path="app/sensor.c", line=3, return_type="void", params=("f32 *",), confidence="discovery"
        )
        snapshot = build_index((source,), (discovery,), BUILD_HASH)
        self.assertEqual(snapshot.diagnostics, ())
        self.assertIsNone(snapshot.find("read_sensor"))
        self.assertEqual(len(snapshot.candidates("read_sensor")), 1)

        snapshot = build_index((source,), (verified,), BUILD_HASH)
        self.assertIs(snapshot.find("read_sensor"), verified)
        self.assertEqual(snapshot.effective_build_hash, BUILD_HASH)

    def test_conflicting_signatures_report_ambiguous(self) -> None:
        source = SourceFile(path="app/a.c", sha256="b" * 64, content="...")
        facts = (
            FunctionFact(name="tick", path="app/a.c", line=1, return_type="void", params=("f32",), confidence="verified"),
            FunctionFact(name="tick", path="app/a.c", line=9, return_type="void", params=("i32",), confidence="verified"),
        )
        snapshot = build_index((source,), facts, BUILD_HASH)
        self.assertEqual([item.reason for item in snapshot.diagnostics], ["ambiguous-signature"])
        self.assertEqual(snapshot.diagnostics[0].code, "EFW0212")
        self.assertIsNone(snapshot.find("tick"))

    def test_duplicate_definitions_report(self) -> None:
        source_a = SourceFile(path="app/a.c", sha256="c" * 64, content="...")
        source_b = SourceFile(path="app/b.c", sha256="d" * 64, content="...")
        facts = (
            FunctionFact(name="tick", path="app/a.c", line=1, return_type="void", params=("f32",), confidence="verified"),
            FunctionFact(name="tick", path="app/b.c", line=1, return_type="void", params=("f32",), confidence="verified"),
        )
        snapshot = build_index((source_a, source_b), facts, BUILD_HASH)
        self.assertEqual([item.reason for item in snapshot.diagnostics], ["duplicate-definition"])
        self.assertEqual(snapshot.diagnostics[0].code, "EFW0212")

    def test_declaration_and_single_definition_are_accepted(self) -> None:
        source = SourceFile(path="app/a.c", sha256="e" * 64, content="...")
        facts = (
            FunctionFact(
                name="tick", path="app/a.c", line=1, return_type="void", params=("f32",), confidence="verified", definition=False
            ),
            FunctionFact(name="tick", path="app/a.c", line=8, return_type="void", params=("f32",), confidence="verified"),
        )
        snapshot = build_index((source,), facts, BUILD_HASH)
        self.assertEqual(snapshot.diagnostics, ())
        self.assertEqual(snapshot.find("tick").line, 8)

    def test_find_definition_ignores_declaration_only(self) -> None:
        source = SourceFile(path="app/a.h", sha256="9" * 64, content="...")
        declaration = FunctionFact(
            name="tick",
            path="app/a.h",
            line=1,
            return_type="void",
            params=(),
            confidence="verified",
            definition=False,
        )
        snapshot = build_index((source,), (declaration,), BUILD_HASH)
        self.assertIs(snapshot.find("tick"), declaration)
        self.assertIsNone(snapshot.find_definition("tick"))

        definition = replace(declaration, line=8, definition=True)
        snapshot = build_index((source,), (declaration, definition), BUILD_HASH)
        self.assertEqual(snapshot.find_definition("tick").line, 8)

    def test_fact_from_unknown_file_reports(self) -> None:
        source = SourceFile(path="app/a.c", sha256="f" * 64, content="...")
        facts = (
            FunctionFact(name="tick", path="app/ghost.c", line=1, return_type="void", params=(), confidence="verified"),
        )
        snapshot = build_index((source,), facts, BUILD_HASH)
        self.assertEqual([item.reason for item in snapshot.diagnostics], ["fact-source-missing"])
        self.assertIsNone(snapshot.find("tick"))

    def test_unknown_confidence_reports(self) -> None:
        source = SourceFile(path="app/a.c", sha256="1" * 64, content="...")
        facts = (FunctionFact(name="tick", path="app/a.c", line=1, return_type="void", params=(), confidence="guessed"),)
        snapshot = build_index((source,), facts, BUILD_HASH)
        self.assertEqual([item.reason for item in snapshot.diagnostics], ["unknown-confidence"])


class RecordIndexTest(unittest.TestCase):
    def record(self, path: str, fields: tuple[str, ...], confidence: str = "verified") -> RecordFact:
        return RecordFact(
            name="SensorContext",
            kind="struct",
            path=path,
            line=1,
            fields=tuple(FieldFact(name=name, type="float", value_type="f32") for name in fields),
            confidence=confidence,
        )

    def test_verified_record_is_findable(self) -> None:
        source = SourceFile(path="src/sensor.h", sha256="2" * 64, content="...")
        record = self.record("src/sensor.h", ("scale",))
        snapshot = build_index((source,), (), BUILD_HASH, (record,))
        self.assertEqual(snapshot.diagnostics, ())
        self.assertIs(snapshot.find_record("SensorContext"), record)

    def test_discovery_record_is_not_findable(self) -> None:
        source = SourceFile(path="src/sensor.h", sha256="3" * 64, content="...")
        snapshot = build_index((source,), (), BUILD_HASH, (self.record("src/sensor.h", ("scale",), "discovery"),))
        self.assertIsNone(snapshot.find_record("SensorContext"))

    def test_conflicting_record_fields_report(self) -> None:
        source = SourceFile(path="src/sensor.h", sha256="4" * 64, content="...")
        snapshot = build_index(
            (source,),
            (),
            BUILD_HASH,
            (self.record("src/sensor.h", ("scale",)), self.record("src/sensor.h", ("gain",))),
        )
        self.assertEqual([item.reason for item in snapshot.diagnostics], ["ambiguous-record"])
        self.assertEqual(snapshot.diagnostics[0].code, "EFW0212")
        self.assertIsNone(snapshot.find_record("SensorContext"))

    def test_record_from_unknown_file_reports(self) -> None:
        source = SourceFile(path="src/sensor.h", sha256="5" * 64, content="...")
        snapshot = build_index((source,), (), BUILD_HASH, (self.record("src/ghost.h", ("scale",)),))
        self.assertEqual([item.reason for item in snapshot.diagnostics], ["record-source-missing"])


if __name__ == "__main__":
    unittest.main()
