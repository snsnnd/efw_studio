"""项目写事务：operation_id 幂等、双 revision、journal 回滚与排他锁。"""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence

from efw_studio.compiler.canonical import digest as canonical_digest
from efw_studio.fsutil import ServiceError, atomic_write, digest as sha256_digest, json_text, revision_of, safe_path

OPERATION_ROOT = ".efw/operations"
LOCK_FILE = ".efw/write.lock"
_OPERATION_ID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$")


class TransactionError(ServiceError):
    """事务失败：code 区分 CONFLICT / TRANSACTION_PENDING / IO。"""


@dataclass(frozen=True)
class FileWrite:
    path: str
    content: bytes
    expected_revision: str


@dataclass(frozen=True)
class TransactionResult:
    revisions: Mapping[str, str]
    replayed: bool


def request_digest(method: str, payload: object) -> str:
    return canonical_digest({"method": method, "payload": payload})


def write_files(
    root: Path,
    *,
    operation_id: str,
    method: str,
    payload: object,
    writes: Sequence[FileWrite],
) -> TransactionResult:
    """原子提交多个项目内文件；任何失败都不留下半写状态。"""
    if not _OPERATION_ID.fullmatch(operation_id or ""):
        raise TransactionError("BAD_PARAMS", "operation_id 非法：使用 1–64 位字母、数字、点、下划线或连字符")
    if not writes:
        raise TransactionError("BAD_PARAMS", "没有可写入的文件")
    payload_hash = request_digest(method, payload)
    record_path = _record_path(root, operation_id)

    existing = _read_json(record_path)
    if existing is not None:
        return _replay_or_conflict(root, record_path, existing, method, payload_hash)

    lock = root / LOCK_FILE
    try:
        _acquire_lock(lock, operation_id)
    except FileExistsError as error:
        raise TransactionError("TRANSACTION_PENDING", "另一个项目写入正在进行") from error

    try:
        _recover_pending(root)
        for write in writes:
            _check_revision(root, write)
        return _commit(root, record_path, operation_id, method, payload_hash, writes)
    finally:
        lock.unlink(missing_ok=True)


def _commit(
    root: Path,
    record_path: Path,
    operation_id: str,
    method: str,
    payload_hash: str,
    writes: Sequence[FileWrite],
) -> TransactionResult:
    journal = {
        "version": 1,
        "operation_id": operation_id,
        "files": [
            _journal_entry(root, write)
            for write in writes
        ],
    }
    record = {
        "version": 1,
        "operation_id": operation_id,
        "method": method,
        "payload_digest": payload_hash,
        "state": "prepared",
        "updated_at": _now(),
    }
    atomic_write(_journal_path(root, operation_id), json_text(journal))
    atomic_write(record_path, json_text(record))

    record["state"] = "committing"
    atomic_write(record_path, json_text(record))
    try:
        for write in writes:
            atomic_write(safe_path(root, write.path), write.content.decode("utf-8"))
    except OSError as error:
        try:
            restored = _rollback(root, journal)
        except Exception:
            restored = False
        if restored:
            record.update(
                {
                    "state": "rolled_back",
                    "updated_at": _now(),
                    "error": {"code": "IO", "message": str(error)},
                }
            )
            atomic_write(record_path, json_text(record))
            raise TransactionError("IO", f"保存失败，已恢复原文件：{error}") from error
        record.update(
            {
                "state": "blocked",
                "updated_at": _now(),
                "error": {
                    "code": "TRANSACTION_PENDING",
                    "message": "保存失败且自动回滚未完成；文件内容与 before/after 都不一致，需人工恢复",
                },
            }
        )
        atomic_write(record_path, json_text(record))
        raise TransactionError(
            "TRANSACTION_PENDING",
            "保存失败且自动回滚未完成；请人工检查并恢复文件",
        ) from error

    revisions = {write.path: revision_of(write.content) for write in writes}
    record.update(
        {
            "state": "committed",
            "result": {"revisions": revisions},
            "updated_at": _now(),
        }
    )
    atomic_write(record_path, json_text(record))
    return TransactionResult(revisions=revisions, replayed=False)


def _replay_or_conflict(
    root: Path,
    record_path: Path,
    record: Mapping[str, object],
    method: str,
    payload_hash: str,
) -> TransactionResult:
    if record.get("method") != method or record.get("payload_digest") != payload_hash:
        raise TransactionError("CONFLICT", "operation_id 已用于另一组保存参数")
    state = record.get("state")
    if state == "committed":
        result = record.get("result")
        revisions = result.get("revisions") if isinstance(result, Mapping) else None
        if not isinstance(revisions, Mapping):
            raise TransactionError("CONFLICT", "operation 记录缺少提交结果")
        return TransactionResult(revisions=dict(revisions), replayed=True)
    if state in ("prepared", "committing"):
        _recover_one(root, record_path, record)
        raise TransactionError("TRANSACTION_PENDING", "上次保存未完成，已尝试恢复；请用新的 operation_id 重试")
    error = record.get("error")
    message = error.get("message") if isinstance(error, Mapping) else "上次保存已失败"
    code = str(error.get("code", "CONFLICT")) if isinstance(error, Mapping) else "CONFLICT"
    raise TransactionError(code, str(message))


def _recover_pending(root: Path) -> None:
    directory = root / OPERATION_ROOT
    if not directory.is_dir():
        return
    for record_path in sorted(directory.glob("*.json")):
        if record_path.name.endswith(".journal.json"):
            continue
        record = _read_json(record_path)
        if record is not None and record.get("state") in ("prepared", "committing"):
            _recover_one(root, record_path, record)


def _recover_one(root: Path, record_path: Path, record: Mapping[str, object]) -> None:
    operation_id = str(record.get("operation_id", ""))
    journal = _read_json(_journal_path(root, operation_id))
    if journal is None or not isinstance(journal.get("files"), list):
        record.update(
            {
                "state": "blocked",
                "updated_at": _now(),
                "error": {"code": "TRANSACTION_PENDING", "message": "缺少 journal，无法自动恢复"},
            }
        )
        atomic_write(record_path, json_text(record))
        raise TransactionError("TRANSACTION_PENDING", "保存中断且缺少 journal，需人工恢复")
    if not _rollback(root, journal):
        record.update(
            {
                "state": "blocked",
                "updated_at": _now(),
                "error": {"code": "TRANSACTION_PENDING", "message": "文件内容与 before/after 都不一致"},
            }
        )
        atomic_write(record_path, json_text(record))
        raise TransactionError("TRANSACTION_PENDING", "保存中断且文件被第三方修改，需人工恢复")
    record.update({"state": "rolled_back", "updated_at": _now()})
    atomic_write(record_path, json_text(record))


def _rollback(root: Path, journal: Mapping[str, object]) -> bool:
    """只在文件等于 before/after 时恢复；第三方内容不覆盖。"""
    files = journal.get("files") if isinstance(journal, Mapping) else None
    if not isinstance(files, list):
        return False
    for entry in files:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("path"), str):
            return False
        path = safe_path(root, entry["path"])
        before = entry.get("before")
        before_bytes = base64.b64decode(before) if isinstance(before, str) else None
        before_sha = entry.get("before_sha")
        after_sha = entry.get("after_sha")
        current = path.read_bytes() if path.is_file() else None
        current_sha = sha256_digest(current) if current is not None else None
        if current_sha == before_sha:
            continue
        if current_sha != after_sha:
            return False
        if before_bytes is None:
            path.unlink(missing_ok=True)
        else:
            _write_bytes(path, before_bytes)
    return True


def _journal_entry(root: Path, write: FileWrite) -> dict:
    path = safe_path(root, write.path)
    before = path.read_bytes() if path.is_file() else None
    return {
        "path": write.path,
        "before": base64.b64encode(before).decode("ascii") if before is not None else None,
        "before_sha": sha256_digest(before) if before is not None else None,
        "after_sha": sha256_digest(write.content),
    }


def _check_revision(root: Path, write: FileWrite) -> None:
    path = safe_path(root, write.path)
    actual = revision_of(path.read_bytes()) if path.is_file() else ""
    if actual != write.expected_revision:
        raise TransactionError("CONFLICT", f"{write.path} 已被外部修改，请重新载入后再保存")


def _record_path(root: Path, operation_id: str) -> Path:
    return root / OPERATION_ROOT / f"{operation_id}.json"


def _journal_path(root: Path, operation_id: str) -> Path:
    return root / OPERATION_ROOT / f"{operation_id}.journal.json"


def _read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, tmp = tempfile.mkstemp(prefix=".efw-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _acquire_lock(path: Path, operation_id: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(descriptor, json_text({"operation_id": operation_id, "pid": os.getpid()}).encode("utf-8"))
    finally:
        os.close(descriptor)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
