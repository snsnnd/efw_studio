"""v2 生成预览/提交：token 校验、原子写、失败恢复与 operation-id 幂等。"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.api import Diagnostic, has_error, sort_diagnostics
from efw_studio.compiler.codegen import generate_artifacts
from efw_studio.compiler.pipeline import check_project
from efw_studio.fsutil import ServiceError, atomic_write, digest, json_text, safe_path
from efw_studio.project import list_generated, project_root

LOCK_FILE = ".efw/generate.lock"
RECORD_ROOT = ".efw/generations"
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def preview(path: str) -> dict:
    root = _root(path)
    snapshot = _snapshot(root)
    checked = check_project(snapshot)
    if not checked.ok or checked.graph is None or checked.plan is None:
        return _failed(checked.diagnostics)
    artifacts, diagnostics = generate_artifacts(
        checked.graph, checked.plan, checked.input_fingerprint or ""
    )
    if has_error(tuple(diagnostics)) or not artifacts:
        return _failed(tuple(sort_diagnostics([*checked.diagnostics, *diagnostics])))
    return {
        "ok": True,
        "token": checked.input_fingerprint,
        "input_fingerprint": checked.input_fingerprint,
        "files": [
            {"name": item.name, "sha256": item.sha256, "content": item.content}
            for item in artifacts
        ],
        "diagnostics": [_diagnostic(item) for item in checked.diagnostics],
    }


def commit(path: str, token: str, operation_id: str) -> dict:
    root = _root(path)
    if not isinstance(token, str) or not token:
        raise ServiceError("BAD_PARAMS", "token 不能为空")
    if not isinstance(operation_id, str) or not _OPERATION_ID.fullmatch(operation_id):
        raise ServiceError("BAD_PARAMS", "operation_id 非法：使用 1–64 位字母、数字、点、下划线或连字符")

    record = _read_record(root, operation_id)
    if record is not None:
        if record.get("token") == token:
            return {
                "ok": True,
                "replayed": True,
                "token": token,
                "files": list(record.get("files") or ()),
                "generated": list_generated(root),
                "diagnostics": [],
            }
        raise ServiceError("CONFLICT", f"operation_id {operation_id} 已用于另一份生成输入")

    lock = root / LOCK_FILE
    try:
        _acquire_lock(lock, operation_id)
    except FileExistsError as error:
        raise ServiceError("CONFLICT", "另一个生成提交正在进行") from error

    try:
        result = preview(str(root))
        if not result["ok"]:
            return result
        if result.get("token") != token:
            raise ServiceError("CONFLICT", "生成预览已过期：源码、模型或构建上下文已变化，请重新预览")

        before: dict[Path, bytes | None] = {}
        written: list[dict[str, str]] = []
        try:
            for item in result["files"]:
                target = _artifact_path(root, item["name"])
                before[target] = target.read_bytes() if target.exists() else None
                atomic_write(target, item["content"])
                written.append({"name": item["name"], "sha256": item["sha256"]})
            record_data = {
                "version": 1,
                "operation_id": operation_id,
                "token": token,
                "applied_at": _now(),
                "files": written,
            }
            atomic_write(root / RECORD_ROOT / f"{operation_id}.json", json_text(record_data))
        except OSError as error:
            _restore(before)
            raise ServiceError("IO", f"写入生成物失败，已恢复原文件：{error}") from error

        return {
            "ok": True,
            "replayed": False,
            "token": token,
            "files": written,
            "generated": list_generated(root),
            "diagnostics": [],
        }
    finally:
        lock.unlink(missing_ok=True)


def _root(path: str) -> Path:
    if not isinstance(path, str) or not path.strip():
        raise ServiceError("BAD_PARAMS", "path 不能为空")
    root = project_root(path)
    manifest = root / "efw.json"
    if not manifest.is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    try:
        model = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ServiceError("BAD_MODEL", f"efw.json 无法读取：{error}") from error
    version = model.get("version") if isinstance(model, dict) else None
    if version != 2 or isinstance(version, bool):
        raise ServiceError("NEEDS_MIGRATION", "该工程不是 v2：请先完成迁移")
    return root


def _snapshot(root: Path):
    from efw_studio.cli import load_snapshot

    try:
        return load_snapshot(root)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise ServiceError("BAD_MODEL", f"无法读取工程：{error}") from error


def _artifact_path(root: Path, name: str) -> Path:
    try:
        relative = Path(name)
        if relative.is_absolute() or "\\" in name or ".." in relative.parts or not name.startswith("generated/"):
            raise ValueError
        return safe_path(root, name)
    except (OSError, ValueError, ServiceError) as error:
        raise ServiceError("BAD_PARAMS", f"生成物路径不安全：{name}") from error


def _restore(before: Mapping[Path, bytes | None]) -> None:
    for path, content in before.items():
        try:
            if content is None:
                path.unlink(missing_ok=True)
            else:
                _write_bytes(path, content)
        except OSError:
            # 恢复失败时保留其余文件继续尝试；错误已在上层报告。
            continue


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


def _read_record(root: Path, operation_id: str) -> Mapping[str, object] | None:
    try:
        data = json.loads((root / RECORD_ROOT / f"{operation_id}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _diagnostic(item: Diagnostic) -> dict:
    return {
        "id": item.id,
        "code": item.code,
        "level": item.level,
        "phase": item.phase,
        "message": item.message,
        "hint": item.hint,
        "file": item.location.file,
        "json_pointer": item.location.json_pointer,
        "node_id": item.location.node_id,
        "link_id": item.location.link_id,
        "reason": item.reason,
        "subject": item.subject,
    }


def _failed(diagnostics) -> dict:
    return {
        "ok": False,
        "token": None,
        "input_fingerprint": None,
        "files": [],
        "diagnostics": [_diagnostic(item) for item in diagnostics],
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
