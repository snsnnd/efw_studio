"""catalog 与库头文件的一致性测试（CI 门禁，不属于 efw check）。"""

import json
import re
import tempfile
import unittest
from pathlib import Path

from efw_studio.studio import errors as E
from efw_studio.studio.catalog import Catalog
from efw_studio.studio.errors import StudioError

ROOT = Path(__file__).resolve().parents[2]
EFW = ROOT / "efw"
CATALOG_PATH = EFW / "catalog" / "components.json"
INCLUDE = EFW / "include"
CONFIG_H = INCLUDE / "efw" / "core" / "config.h"

ID_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
STRIP_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
INCLUDE_RE = re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.M)


def _load_catalog():
    with CATALOG_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read(path):
    return path.read_text(encoding="utf-8")


def _header_scope(path):
    """返回头文件本身 + 其递归包含的 efw 头文件文本。"""
    seen = set()
    parts = []

    def visit(current):
        if current in seen or not current.exists():
            return
        seen.add(current)
        text = _read(current)
        parts.append(text)
        for include in INCLUDE_RE.findall(text):
            if include.startswith("efw/"):
                visit(INCLUDE / include)

    visit(path)
    return "\n".join(parts)


def _strip_comments(text):
    return STRIP_COMMENTS.sub("", text)


class CatalogConsistencyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = _load_catalog()
        cls.entries = cls.catalog["components"]
        cls.config_text = _strip_comments(_read(CONFIG_H))

    def test_headers_exist(self):
        for entry in self.entries:
            header = entry["emit"]["header"]
            with self.subTest(component=entry["id"]):
                self.assertTrue((INCLUDE / header).is_file(), f"缺少头文件 {header}")

    def test_ops_and_ctx_types_declared(self):
        for entry in self.entries:
            emit = entry["emit"]
            text = _header_scope(INCLUDE / emit["header"])
            base = emit.get("base_header")
            if base:
                text += "\n" + _header_scope(INCLUDE / base)
            with self.subTest(component=entry["id"]):
                self.assertIn(emit["ops_type"], text)
                ctx_type = emit.get("ctx_type")
                if ctx_type:
                    self.assertIn(ctx_type, text)

    def test_config_params_have_real_macros(self):
        for entry in self.entries:
            for param in entry["params"]:
                if param["scope"] != "config":
                    continue
                macro = param.get("maps_to", "")
                with self.subTest(component=entry["id"], param=param["key"]):
                    self.assertTrue(macro, "config 参数缺少 maps_to")
                    self.assertRegex(self.config_text, r"#\s*define\s+%s\b" % re.escape(macro))

    def test_every_param_has_scope(self):
        for entry in self.entries:
            for param in entry["params"]:
                with self.subTest(component=entry["id"], param=param.get("key")):
                    self.assertIn(param.get("scope"), ("config", "instance"))

    def test_id_matches_kind(self):
        prefixes = {"algorithm": "algo"}
        for entry in self.entries:
            with self.subTest(component=entry["id"]):
                self.assertRegex(entry["id"], ID_RE)
                expected = prefixes.get(entry["kind"], entry["kind"])
                self.assertEqual(entry["id"].split(".", 1)[0], expected)

    def test_instance_params_exist_in_struct(self):
        for entry in self.entries:
            text = _header_scope(INCLUDE / entry["emit"]["header"])
            base = entry["emit"].get("base_header")
            if base:
                text += "\n" + _header_scope(INCLUDE / base)
            for param in entry["params"]:
                if param["scope"] != "instance":
                    continue
                with self.subTest(component=entry["id"], param=param["key"]):
                    self.assertRegex(text, r"\b%s\b" % re.escape(param["key"]))

    def test_catalog_shape(self):
        self.assertEqual(self.catalog["schema"], 1)
        self.assertTrue(self.catalog["efw_version"])
        ids = [entry["id"] for entry in self.entries]
        self.assertEqual(len(ids), len(set(ids)), "catalog id 重复")
        for entry in self.entries:
            with self.subTest(component=entry["id"]):
                self.assertIn("resources", entry)
                self.assertIn("io", entry)
                self.assertIn("register", entry["emit"])


class RejectedKindTest(unittest.TestCase):
    """蓝图原语不是 catalog kind（契约 §5.7）。"""

    def test_state_machine_entry_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "efw"
            catalog_path = root / "catalog" / "components.json"
            catalog_path.parent.mkdir(parents=True)
            payload = {
                "schema": 1,
                "efw_version": "0.12.0",
                "components": [
                    {"id": "hal.uart", "kind": "hal"},
                    {"id": "state.demo", "kind": "state_machine"},
                ],
            }
            catalog_path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(StudioError) as caught:
                Catalog.load(root)
        self.assertEqual(caught.exception.code, E.KIND_REJECTED)
        self.assertEqual(caught.exception.path, "/components/1/kind")


if __name__ == "__main__":
    unittest.main()
