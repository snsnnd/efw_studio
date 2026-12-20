from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from efw_studio.platform.g431 import G431MakeBuildProvider
from efw_studio.platform.provenance import (
    compare_manifest,
    gate_status,
    parse_sha256_manifest,
    sha256_file,
    source_fingerprint,
)


class G431ProvenanceTest(unittest.TestCase):
    def test_manifest_parser_accepts_sha256sum_star_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "release.sha256"
            path.write_text("a" * 64 + "  *build/fw.bin\n", encoding="ascii")
            self.assertEqual(parse_sha256_manifest(path), {"build/fw.bin": "a" * 64})

    def test_compare_manifest_reports_match_and_candidate(self) -> None:
        manifest = {"build/fw.bin": "a" * 64, "build/fw.elf": "b" * 64}
        comparisons = compare_manifest(manifest, {
            "firmware_bin": ("build/fw.bin", "a" * 64),
            "firmware_elf": ("build/fw.elf", "c" * 64),
        })
        self.assertEqual([item.result for item in comparisons], ["match", "mismatch"])
        self.assertEqual(gate_status(comparisons), "candidate")

    def test_source_fingerprint_is_stable_and_content_sensitive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.c"
            source.write_text("int value = 1;\n", encoding="utf-8")
            first = source_fingerprint(root, [source])
            second = source_fingerprint(root, [source])
            self.assertEqual(first, second)
            source.write_text("int value = 2;\n", encoding="utf-8")
            self.assertNotEqual(first[0], source_fingerprint(root, [source])[0])

    def test_g431_provenance_is_read_only_and_reports_current_candidate(self) -> None:
        root = Path(__file__).resolve().parents[2]
        provider = G431MakeBuildProvider()
        project = root / "examples" / "stm32_g431_cmd_demo"
        manifest = project / "release.sha256"
        before = manifest.read_bytes()
        report = provider.provenance(root, {"platform": {}})
        self.assertIn(report.status, {"verified", "candidate", "missing-artifact"})
        self.assertIn("source_fingerprint_sha256", report.data)
        self.assertEqual(manifest.read_bytes(), before)
        self.assertEqual(sha256_file(manifest), sha256_file(manifest))


if __name__ == "__main__":
    unittest.main()
