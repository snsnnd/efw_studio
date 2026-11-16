"""catalog 单条源文件与聚合文件的一致性测试（CI 门禁）。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "efw" / "catalog"
SOURCES = CATALOG / "components"
AGGREGATE = CATALOG / "components.json"
MANIFEST = CATALOG / "manifest.json"


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class CatalogSourcesTest(unittest.TestCase):
    def entries(self) -> list[dict]:
        entries: list[dict] = []
        seen: set[str] = set()
        for path in sorted(SOURCES.rglob("*.json")):
            entry = _json(path)
            self.assertEqual(path.stem, entry["id"], f"{path} 文件名必须等于组件 id")
            self.assertEqual(path.parent.name, entry["kind"], f"{path} 目录必须等于组件 kind")
            self.assertNotIn(entry["id"], seen, f"组件 id 重复：{entry['id']}")
            seen.add(entry["id"])
            entries.append(entry)
        return entries

    def test_sources_match_aggregate(self) -> None:
        expected = sorted(self.entries(), key=lambda item: item["id"])
        aggregate = _json(AGGREGATE)
        self.assertEqual(aggregate["components"], expected)

    def test_manifest_matches_aggregate(self) -> None:
        manifest = _json(MANIFEST)
        aggregate = _json(AGGREGATE)
        self.assertEqual(aggregate["schema"], manifest["schema"])
        self.assertEqual(aggregate["efw_version"], manifest["efw_version"])

    def test_aggregate_is_sorted_by_id(self) -> None:
        identifiers = [entry["id"] for entry in _json(AGGREGATE)["components"]]
        self.assertEqual(identifiers, sorted(identifiers))


if __name__ == "__main__":
    unittest.main()
