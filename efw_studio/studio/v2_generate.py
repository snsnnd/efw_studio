"""v2 生成预览/提交：token 校验、原子写、失败恢复与 operation-id 幂等。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.api import COMPILER_VERSION, RUNTIME_ABI, Diagnostic
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.fsutil import ServiceError, atomic_write, json_text, safe_path
from efw_studio.project import list_generated, project_root

LOCK_FILE = ".efw/generate.lock"
RECORD_ROOT = ".efw/generations"
MANIFEST_FILE = "efw.lock"
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def preview(path: str) -> dict:
    root = _root(path)
    snapshot = _snapshot(root)
    result = compile_project(snapshot)
    if not result.ok or not result.artifacts:
        return _failed(result.diagnostics)
    return {
        "ok": True,
        "token": result.input_fingerprint,
        "input_fingerprint": result.input_fingerprint,
        "files": [
            {"name": item.name, "sha256": item.sha256, "content": item.content}
            for item in result.artifacts
        ],
        "diagnostics": [_diagnostic(item) for item in result.diagnostics],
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

        previous = read_manifest(root) or {}
        before: dict[Path, bytes | None] = {}
        written: list[dict[str, str]] = []
        removed: list[str] = []
        record_target = root / RECORD_ROOT / f"{operation_id}.json"
        manifest_target = root / MANIFEST_FILE
        try:
            for item in result["files"]:
                target = _artifact_path(root, item["name"])
                before[target] = target.read_bytes() if target.exists() else None
                atomic_write(target, item["content"])
                written.append({"name": item["name"], "sha256": item["sha256"]})

            # 只删除上一份清单声明、且当前内容仍等于旧摘要的多余产物。
            produced = {item["name"] for item in written}
            old_artifacts = previous.get("artifacts")
            if isinstance(old_artifacts, Mapping):
                for name, old_sha in sorted(old_artifacts.items()):
                    if not isinstance(name, str) or name in produced:
                        continue
                    if not name.startswith("generated/"):
                        continue
                    target = _artifact_path(root, name)
                    if not target.is_file() or _sha256_file(target) != old_sha:
                        continue
                    before[target] = target.read_bytes()
                    target.unlink()
                    removed.append(name)

            record_data = {
                "version": 1,
                "operation_id": operation_id,
                "token": token,
                "applied_at": _now(),
                "files": written,
            }
            before[record_target] = record_target.read_bytes() if record_target.exists() else None
            atomic_write(record_target, json_text(record_data))

            manifest_data = {
                "version": 1,
                "schema_version": 2,
                "compiler_version": COMPILER_VERSION,
                "runtime_abi": RUNTIME_ABI,
                "input_fingerprint": token,
                "operation_id": operation_id,
                "committed_at": _now(),
                "artifacts": {item["name"]: item["sha256"] for item in written},
            }
            before[manifest_target] = manifest_target.read_bytes() if manifest_target.exists() else None
            atomic_write(manifest_target, json_text(manifest_data))
        except OSError as error:
            _restore(before)
            raise ServiceError("IO", f"写入生成物失败，已恢复原文件：{error}") from error

        return {
            "ok": True,
            "replayed": False,
            "token": token,
            "files": written,
            "generated": list_generated(root),
            "removed": removed,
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
        raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
    return root


def _snapshot(root: Path):
    from efw_studio.project_session import load_snapshot

    try:
        return load_snapshot(root)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise ServiceError("BAD_MODEL", f"无法读取工程：{error}") from error


def read_manifest(root: Path) -> dict | None:
    """读取最近一次成功提交的 efw.lock；缺失或损坏返回 None。"""
    try:
        data = json.loads((root / MANIFEST_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def current_fingerprint(root: Path) -> str | None:
    """用当前模型与源码重新计算生成输入指纹；检查失败返回 None。"""
    checked = check_project(_snapshot(root))
    return checked.input_fingerprint


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def artifact_mismatches(root: Path, manifest: Mapping[str, object] | None = None) -> tuple[list[str], list[str]]:
    """Return missing and changed generated artifacts from an existing manifest."""
    data = manifest if manifest is not None else read_manifest(root)
    artifacts = data.get("artifacts") if isinstance(data, Mapping) else None
    if not isinstance(artifacts, Mapping):
        return [], []
    missing: list[str] = []
    changed: list[str] = []
    for name, expected in sorted(artifacts.items()):
        if not isinstance(name, str) or not isinstance(expected, str):
            continue
        target = root / name
        if not target.is_file():
            missing.append(name)
        elif _sha256_file(target) != expected:
            changed.append(name)
    return missing, changed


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


def list_operations(root: Path) -> list[dict]:
    """List successful generation operations in stable order."""
    directory = root / RECORD_ROOT
    if not directory.is_dir():
        return []
    records: list[dict] = []
    for path in sorted(directory.glob("*.json")):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


def get_operation(root: Path, operation_id: str) -> dict | None:
    value = _read_record(root, operation_id)
    return dict(value) if isinstance(value, Mapping) else None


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
