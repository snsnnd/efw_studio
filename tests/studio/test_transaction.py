"""写事务：双 revision、operation 幂等、锁与 journal 恢复。"""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from efw_studio.fsutil import digest, revision_of
from efw_studio.studio import transaction
from efw_studio.studio.transaction import FileWrite, TransactionError, write_files


class TransactionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_tx_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.model = b'{"version": 2, "name": "tx"}'
        self.layout = b'{"version": 1, "nodes": {}, "views": {}}'
        (self.root / "efw.json").write_bytes(self.model)

    def writes(self) -> list[FileWrite]:
        return [
            FileWrite("efw.json", b'{"version": 2, "name": "tx2"}', revision_of(self.model)),
            FileWrite("layout.json", self.layout, ""),
        ]

    def test_commit_and_replay(self) -> None:
        first = write_files(
            self.root,
            operation_id="op-1",
            method="blueprint.save",
            payload={"model": 1},
            writes=self.writes(),
        )
        self.assertFalse(first.replayed)
        self.assertEqual((self.root / "efw.json").read_bytes(), b'{"version": 2, "name": "tx2"}')
        self.assertEqual((self.root / "layout.json").read_bytes(), self.layout)
        self.assertEqual(first.revisions["layout.json"], revision_of(self.layout))
        self.assertFalse((self.root / ".efw" / "write.lock").exists())

        second = write_files(
            self.root,
            operation_id="op-1",
            method="blueprint.save",
            payload={"model": 1},
            writes=self.writes(),
        )
        self.assertTrue(second.replayed)
        self.assertEqual(second.revisions, first.revisions)

    def test_any_revision_conflict_writes_nothing(self) -> None:
        before = (self.root / "efw.json").read_bytes()
        writes = [
            FileWrite("efw.json", b"new", revision_of(before)),
            FileWrite("layout.json", self.layout, revision_of(b"other")),
        ]
        with self.assertRaises(TransactionError) as raised:
            write_files(self.root, operation_id="op-2", method="save", payload={}, writes=writes)
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertEqual((self.root / "efw.json").read_bytes(), before)
        self.assertFalse((self.root / "layout.json").exists())

    def test_operation_id_with_different_payload_conflicts(self) -> None:
        write_files(self.root, operation_id="op-3", method="save", payload={"a": 1}, writes=self.writes())
        with self.assertRaises(TransactionError) as raised:
            write_files(self.root, operation_id="op-3", method="save", payload={"a": 2}, writes=self.writes())
        self.assertEqual(raised.exception.code, "CONFLICT")

    def test_existing_lock_blocks_write(self) -> None:
        lock = self.root / ".efw" / "write.lock"
        lock.parent.mkdir(parents=True)
        lock.write_text("busy", encoding="utf-8")
        with self.assertRaises(TransactionError) as raised:
            write_files(self.root, operation_id="op-4", method="save", payload={}, writes=self.writes())
        self.assertEqual(raised.exception.code, "TRANSACTION_PENDING")

    def test_mid_write_failure_rolls_back(self) -> None:
        before = (self.root / "efw.json").read_bytes()
        real = transaction.atomic_write
        calls = {"count": 0}

        def flaky(path, content):
            calls["count"] += 1
            if calls["count"] == 5:
                raise OSError("disk full")
            real(path, content)

        with mock.patch.object(transaction, "atomic_write", side_effect=flaky):
            with self.assertRaises(TransactionError) as raised:
                write_files(self.root, operation_id="op-5", method="save", payload={}, writes=self.writes())
        self.assertEqual(raised.exception.code, "IO")
        self.assertEqual((self.root / "efw.json").read_bytes(), before)
        self.assertFalse((self.root / "layout.json").exists())
        record = json.loads((self.root / ".efw" / "operations" / "op-5.json").read_text(encoding="utf-8"))
        self.assertEqual(record["state"], "rolled_back")

    def test_failed_rollback_blocks_instead_of_claiming_restore(self) -> None:
        real = transaction.atomic_write
        calls = {"count": 0}

        def flaky(path, content):
            calls["count"] += 1
            if calls["count"] == 5:
                real(self.root / "efw.json", "third-party")
                raise OSError("disk full")
            real(path, content)

        with mock.patch.object(transaction, "atomic_write", side_effect=flaky):
            with self.assertRaises(TransactionError) as raised:
                write_files(self.root, operation_id="op-rollback-fail", method="save", payload={}, writes=self.writes())
        self.assertEqual(raised.exception.code, "TRANSACTION_PENDING")
        self.assertEqual((self.root / "efw.json").read_bytes(), b"third-party")
        record = json.loads(
            (self.root / ".efw" / "operations" / "op-rollback-fail.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["state"], "blocked")

    def test_pending_journal_recovers_before_new_write(self) -> None:
        operation = self.root / ".efw" / "operations"
        operation.mkdir(parents=True)
        after = b'{"version": 2, "name": "after"}'
        (self.root / "efw.json").write_bytes(after)
        journal = {
            "version": 1,
            "operation_id": "old",
            "files": [
                {
                    "path": "efw.json",
                    "before": base64.b64encode(self.model).decode("ascii"),
                    "before_sha": digest(self.model),
                    "after_sha": digest(after),
                }
            ],
        }
        (operation / "old.json").write_text(
            json.dumps({"version": 1, "operation_id": "old", "method": "save", "payload_digest": "x", "state": "committing"}),
            encoding="utf-8",
        )
        (operation / "old.journal.json").write_text(json.dumps(journal), encoding="utf-8")
        write_files(self.root, operation_id="op-6", method="save", payload={}, writes=self.writes())
        record = json.loads((operation / "old.json").read_text(encoding="utf-8"))
        self.assertEqual(record["state"], "rolled_back")
        self.assertEqual((self.root / "efw.json").read_bytes(), b'{"version": 2, "name": "tx2"}')

    def test_third_party_content_blocks_recovery(self) -> None:
        operation = self.root / ".efw" / "operations"
        operation.mkdir(parents=True)
        (self.root / "efw.json").write_bytes(b"third-party")
        journal = {
            "version": 1,
            "operation_id": "old",
            "files": [
                {
                    "path": "efw.json",
                    "before": base64.b64encode(self.model).decode("ascii"),
                    "before_sha": digest(self.model),
                    "after_sha": digest(b"after"),
                }
            ],
        }
        (operation / "old.json").write_text(
            json.dumps({"version": 1, "operation_id": "old", "method": "save", "payload_digest": "x", "state": "prepared"}),
            encoding="utf-8",
        )
        (operation / "old.journal.json").write_text(json.dumps(journal), encoding="utf-8")
        with self.assertRaises(TransactionError) as raised:
            write_files(self.root, operation_id="op-7", method="save", payload={}, writes=self.writes())
        self.assertEqual(raised.exception.code, "TRANSACTION_PENDING")
        self.assertEqual((self.root / "efw.json").read_bytes(), b"third-party")
        record = json.loads((operation / "old.json").read_text(encoding="utf-8"))
        self.assertEqual(record["state"], "blocked")


if __name__ == "__main__":
    unittest.main()
