"""v2 生成事务：预览、token、幂等、锁与失败恢复。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.fsutil import ServiceError
from efw_studio.studio import v2_generate

ARTIFACTS = (
    "generated/efw_generated.h",
    "generated/efw_app.c",
    "generated/efw_slots.h",
    "generated/efw_slots.c",
    "generated/blueprint.ir.json",
    "generated/schedule.json",
    "generated/efw_host_main.c",
    "generated/CMakeLists.txt",
)


def write_v2(root: Path) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "efw.json").write_text(
        json.dumps(
            {
                "version": 2,
                "name": "gen_v2",
                "tick_ms": 1,
                "platform": {"kind": "host", "profile": "host_default"},
                "components": [
                    {"id": "m", "type": "module", "source_dir": "src"},
                    {"id": "tick", "type": "task.tick", "parent": "m"},
                ],
                "links": [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


class V2GenerateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_v2_gen_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write_v2(self.root)

    def fields(self) -> dict:
        return {item["name"]: item["content"] for item in v2_generate.preview(str(self.root))["files"]}

    def test_preview_is_read_only(self) -> None:
        result = v2_generate.preview(str(self.root))
        self.assertTrue(result["ok"], msg=result["diagnostics"])
        self.assertEqual(len(result["token"]), 64)
        self.assertEqual([item["name"] for item in result["files"]], list(ARTIFACTS))
        self.assertFalse((self.root / "generated").exists())

    def test_commit_writes_and_replays(self) -> None:
        preview = v2_generate.preview(str(self.root))
        first = v2_generate.commit(str(self.root), preview["token"], "gen-op-1")
        self.assertTrue(first["ok"])
        self.assertFalse(first["replayed"])
        for name in ARTIFACTS:
            self.assertTrue((self.root / name).is_file(), name)
        self.assertTrue((self.root / ".efw" / "generations" / "gen-op-1.json").is_file())
        self.assertTrue((self.root / "efw.lock").is_file())
        lock = json.loads((self.root / "efw.lock").read_text(encoding="utf-8"))
        self.assertEqual(lock["input_fingerprint"], preview["token"])
        self.assertEqual(set(lock["artifacts"]), set(ARTIFACTS))
        self.assertNotIn("efw.lock", lock["artifacts"])
        self.assertFalse((self.root / ".efw" / "generate.lock").exists())

        second = v2_generate.commit(str(self.root), preview["token"], "gen-op-1")
        self.assertTrue(second["replayed"])
        self.assertEqual(second["files"], first["files"])

    def test_commit_removes_safe_stale_artifacts(self) -> None:
        first = v2_generate.preview(str(self.root))
        v2_generate.commit(str(self.root), first["token"], "stale-op-1")
        host_main = self.root / "generated" / "efw_host_main.c"
        self.assertTrue(host_main.is_file())

        (self.root / "src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
        second = v2_generate.preview(str(self.root))
        self.assertTrue(second["ok"], second["diagnostics"])
        self.assertNotIn("generated/efw_host_main.c", {item["name"] for item in second["files"]})
        result = v2_generate.commit(str(self.root), second["token"], "stale-op-2")
        self.assertIn("generated/efw_host_main.c", result["removed"])
        self.assertFalse(host_main.exists())

    def test_commit_keeps_modified_stale_artifacts(self) -> None:
        first = v2_generate.preview(str(self.root))
        v2_generate.commit(str(self.root), first["token"], "stale-op-1")
        host_main = self.root / "generated" / "efw_host_main.c"
        host_main.write_text("/* hand edited */\n", encoding="utf-8")

        (self.root / "src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
        second = v2_generate.preview(str(self.root))
        self.assertTrue(second["ok"], second["diagnostics"])
        result = v2_generate.commit(str(self.root), second["token"], "stale-op-2")
        self.assertNotIn("generated/efw_host_main.c", result["removed"])
        self.assertEqual(host_main.read_text(encoding="utf-8"), "/* hand edited */\n")

    def test_wrong_token_is_conflict(self) -> None:
        v2_generate.preview(str(self.root))
        with self.assertRaises(ServiceError) as raised:
            v2_generate.commit(str(self.root), "0" * 64, "gen-op-1")
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertFalse((self.root / "generated").exists())

    def test_existing_lock_blocks_commit(self) -> None:
        preview = v2_generate.preview(str(self.root))
        lock = self.root / ".efw" / "generate.lock"
        lock.parent.mkdir(parents=True)
        lock.write_text("busy", encoding="utf-8")
        with self.assertRaises(ServiceError) as raised:
            v2_generate.commit(str(self.root), preview["token"], "gen-op-1")
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertFalse((self.root / "generated").exists())

    def test_write_failure_restores_previous_bytes(self) -> None:
        preview = v2_generate.preview(str(self.root))
        generated = self.root / "generated"
        generated.mkdir()
        previous = generated / "efw_app.c"
        previous.write_bytes(b"old")
        real = v2_generate.atomic_write
        calls = {"count": 0}

        def flaky(path, content):
            calls["count"] += 1
            if calls["count"] == 3:
                raise OSError("disk full")
            real(path, content)

        with mock.patch.object(v2_generate, "atomic_write", side_effect=flaky):
            with self.assertRaises(ServiceError) as raised:
                v2_generate.commit(str(self.root), preview["token"], "gen-op-1")
        self.assertEqual(raised.exception.code, "IO")
        self.assertEqual(previous.read_bytes(), b"old")
        self.assertFalse((generated / "efw_generated.h").exists())
        self.assertFalse((self.root / ".efw" / "generations" / "gen-op-1.json").exists())

    def test_v1_project_is_rejected(self) -> None:
        (self.root / "efw.json").write_text(
            json.dumps({"version": 1, "name": "old"}), encoding="utf-8"
        )
        with self.assertRaises(ServiceError) as raised:
            v2_generate.preview(str(self.root))
        self.assertEqual(raised.exception.code, "NEEDS_MIGRATION")


if __name__ == "__main__":
    unittest.main()
