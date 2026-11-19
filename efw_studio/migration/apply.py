"""v1 → v2 迁移 apply：token 比对、备份、原子提交与失败回滚。

apply 是显式操作：不生成、不构建、不烧录；迁移后 ``check`` 无 error 才算成功。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from efw_studio.fsutil import atomic_write, digest, json_text
from efw_studio.compiler.api import (
    EFW0600,
    Diagnostic,
    DiagnosticLocation,
    sort_diagnostics,
)
from efw_studio.compiler.pipeline import check_project
from efw_studio.migration.dryrun import (
    MODEL_FILE,
    MigrationReport,
    plan_migration,
)

LAYOUT_FILE = "layout.json"
BACKUP_ROOT = ".efw/backups"
RECORD_ROOT = ".efw/migrations"
LOCK_FILE = ".efw/migrate.lock"
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass(frozen=True)
class ApplyReport:
    project: Path
    status: str
    operation_id: str | None
    token: str
    backup: str | None
    files: tuple[Mapping[str, str], ...]
    check_ok: bool | None
    diagnostics: tuple[Diagnostic, ...]

    @property
    def ok(self) -> bool:
        return self.status in ("applied", "already-applied", "noop")

    @property
    def exit_code(self) -> int:
        if self.ok:
            return 0
        return 2 if self.status == "invalid" else 1

    def as_dict(self) -> dict:
        return {
            "project": self.project.as_posix(),
            "mode": "apply",
            "status": self.status,
            "operation_id": self.operation_id,
            "token": self.token,
            "backup": self.backup,
            "files": [dict(item) for item in self.files],
            "check_ok": self.check_ok,
            "diagnostics": [_diagnostic_dict(item) for item in self.diagnostics],
        }


def apply_migration(
    project: Path,
    *,
    token: str,
    operation_id: str,
    registry_path: Path | None = None,
    context: Mapping[str, object] | None = None,
    defines: tuple[tuple[str, str], ...] = (),
) -> ApplyReport:
    """提交迁移候选；所有失败路径都不留下半迁移工程。"""
    root = project.resolve()
    if root.is_file():
        root = root.parent
    if not _OPERATION_ID.fullmatch(operation_id or ""):
        return _invalid(
            root,
            operation_id,
            token,
            "operation-id-invalid",
            f"operation-id 非法：{operation_id!r}",
            "使用 1–64 位字母、数字、点、下划线或连字符，且以字母或数字开头",
        )

    report = plan_migration(root, registry_path, context, defines=defines)
    if report.source_version == 2:
        record = _read_record(root, operation_id)
        if record is not None:
            if record.get("token") == token:
                return _from_report(
                    report,
                    "already-applied",
                    operation_id,
                    token=token,
                    backup=record.get("backup"),
                )
            return _invalid(
                root,
                operation_id,
                report.token,
                "operation-id-conflict",
                f"operation-id {operation_id} 已用于另一份迁移输入",
                "使用新的 operation-id；相同输入重复 apply 才会幂等",
            )
        return _from_report(report, "noop", operation_id)

    if not report.ready or report.blockers:
        return _from_report(report, "blocked", operation_id)
    if report.check_ok is not True:
        return _from_report(report, "blocked", operation_id)
    if report.token != token:
        return _invalid(
            root,
            operation_id,
            report.token,
            "token-mismatch",
            "迁移 token 与当前输入不一致",
            "重新运行 --dry-run 获取新 token；apply 必须重复相同的 --context-*/--define 参数",
        )

    record = _read_record(root, operation_id)
    if record is not None:
        return _invalid(
            root,
            operation_id,
            report.token,
            "operation-id-conflict",
            f"operation-id {operation_id} 已存在，但工程仍是 v1",
            "检查 .efw/migrations 与备份后人工处理；不要复用旧 operation-id",
        )

    lock = root / LOCK_FILE
    try:
        _acquire_lock(lock, operation_id)
    except FileExistsError:
        return _invalid(
            root,
            operation_id,
            report.token,
            "migration-busy",
            "另一个迁移正在进行",
            f"等待其结束并确认 {LOCK_FILE} 已删除后重试",
        )

    model_path = root / MODEL_FILE
    layout_path = root / LAYOUT_FILE
    try:
        try:
            model_bytes = model_path.read_bytes()
        except OSError as error:
            return _invalid(
                root,
                operation_id,
                report.token,
                "apply-io-error",
                f"无法读取 {MODEL_FILE}：{error}",
                "检查文件权限后重试",
            )
        layout_bytes = layout_path.read_bytes() if layout_path.exists() else None
        original_digest = _original_digest(model_bytes, layout_bytes)

        try:
            backup_dir = _create_backup(root, original_digest, model_bytes, layout_bytes)
        except _BackupConflict as error:
            return _invalid(
                root,
                operation_id,
                report.token,
                "backup-conflict",
                str(error),
                "保留现有备份；确认其来源后人工处理，不能覆盖",
            )
        except OSError as error:
            return _invalid(
                root,
                operation_id,
                report.token,
                "apply-io-error",
                f"无法创建备份：{error}",
                "检查 .efw/backups 权限后重试",
            )

        written: dict[str, bytes] = {}
        try:
            model_text = json_text(report.candidate)
            layout_text = json_text(report.layout)
            atomic_write(model_path, model_text)
            written[MODEL_FILE] = model_text.encode("utf-8")
            atomic_write(layout_path, layout_text)
            written[LAYOUT_FILE] = layout_text.encode("utf-8")

            check = _post_check(root, defines)
            if not check.ok:
                restore = _restore_with_report(root, model_bytes, layout_bytes)
                diagnostics = [
                    _diagnostic(
                        "post-check-failed",
                        "迁移后检查未通过，原文件已恢复" if restore is None else "迁移后检查未通过，回滚失败",
                        "修复候选模型或源码问题后重新 dry-run；备份保留在 .efw/backups",
                    ),
                    *((restore,) if restore is not None else ()),
                    *check.diagnostics,
                ]
                return ApplyReport(
                    project=root,
                    status="blocked",
                    operation_id=operation_id,
                    token=report.token,
                    backup=_relative(root, backup_dir),
                    files=(),
                    check_ok=False,
                    diagnostics=tuple(sort_diagnostics(diagnostics)),
                )

            record_data = {
                "version": 1,
                "operation_id": operation_id,
                "token": report.token,
                "backup": _relative(root, backup_dir),
                "applied_at": _now(),
                "files": [
                    {"path": path, "sha256": digest(content)}
                    for path, content in sorted(written.items())
                ],
            }
            atomic_write(_record_path(root, operation_id), json_text(record_data))
            return ApplyReport(
                project=root,
                status="applied",
                operation_id=operation_id,
                token=report.token,
                backup=_relative(root, backup_dir),
                files=tuple(
                    {"path": path, "sha256": digest(content)}
                    for path, content in sorted(written.items())
                ),
                check_ok=True,
                diagnostics=report.diagnostics,
            )
        except OSError as error:
            restore = _restore_with_report(root, model_bytes, layout_bytes)
            return _invalid(
                root,
                operation_id,
                report.token,
                "apply-io-error",
                f"写入迁移结果失败：{error}",
                "原文件已恢复；确认磁盘与权限后重试" if restore is None else "回滚失败，立即从 .efw/backups 手工恢复",
                extra=(restore,) if restore is not None else (),
            )
    finally:
        # 任何失败路径都必须释放锁；恢复本身失败也不能留下永久 migration-busy。
        _release_lock(lock)


def _from_report(
    report: MigrationReport,
    status: str,
    operation_id: str,
    *,
    token: str | None = None,
    backup: str | None = None,
) -> ApplyReport:
    return ApplyReport(
        project=report.project,
        status=status,
        operation_id=operation_id,
        token=token if token is not None else report.token,
        backup=backup,
        files=(),
        check_ok=report.check_ok,
        diagnostics=report.diagnostics,
    )


def _invalid(
    root: Path,
    operation_id: str | None,
    token: str,
    reason: str,
    message: str,
    hint: str,
    *,
    extra: tuple[Diagnostic, ...] = (),
) -> ApplyReport:
    return ApplyReport(
        project=root,
        status="invalid",
        operation_id=operation_id,
        token=token,
        backup=None,
        files=(),
        check_ok=None,
        diagnostics=(
            _diagnostic(reason, message, hint),
            *extra,
        ),
    )


def _diagnostic(reason: str, message: str, hint: str) -> Diagnostic:
    return Diagnostic(
        code=EFW0600,
        level="error",
        phase="migrate",
        message=message,
        hint=hint,
        location=DiagnosticLocation(file=MODEL_FILE, json_pointer=None),
        subject="migration",
        reason=reason,
    )


def _diagnostic_dict(item: Diagnostic) -> dict:
    return {
        "id": item.id,
        "code": item.code,
        "level": item.level,
        "phase": item.phase,
        "reason": item.reason,
        "message": item.message,
        "hint": item.hint,
        "file": item.location.file,
        "json_pointer": item.location.json_pointer,
        "node_id": item.location.node_id,
        "link_id": item.location.link_id,
    }


def _post_check(root: Path, defines: tuple[tuple[str, str], ...]):
    # 延迟导入：cli 顶层导入本模块，避免循环依赖。
    from efw_studio.project_session import load_snapshot

    return check_project(load_snapshot(root, defines=defines))


def _acquire_lock(path: Path, operation_id: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(descriptor, json_text({"operation_id": operation_id, "pid": os.getpid()}).encode("utf-8"))
    finally:
        os.close(descriptor)


def _release_lock(path: Path) -> None:
    path.unlink(missing_ok=True)


def _original_digest(model: bytes, layout: bytes | None) -> str:
    return digest(
        json.dumps(
            {
                "efw.json": digest(model),
                "layout.json": digest(layout) if layout is not None else None,
            },
            sort_keys=True,
        )
    )


class _BackupConflict(RuntimeError):
    pass


def _create_backup(
    root: Path,
    original_digest: str,
    model: bytes,
    layout: bytes | None,
) -> Path:
    backup_dir = root / BACKUP_ROOT / original_digest
    manifest = {
        "version": 1,
        "original_digest": original_digest,
        "files": [
            {"path": MODEL_FILE, "sha256": digest(model), "existed": True},
            {
                "path": LAYOUT_FILE,
                "sha256": digest(layout) if layout is not None else None,
                "existed": layout is not None,
            },
        ],
    }
    if backup_dir.exists():
        existing = _read_manifest(backup_dir)
        if (
            existing is not None
            and _same_manifest(existing, manifest)
            and _backup_bytes_match(backup_dir, model, layout)
        ):
            return backup_dir
        raise _BackupConflict(f"备份目录内容与当前原文件不一致：{_relative(root, backup_dir)}")

    backup_dir.mkdir(parents=True)
    try:
        _write_bytes(backup_dir / "files" / MODEL_FILE, model)
        if layout is not None:
            _write_bytes(backup_dir / "files" / LAYOUT_FILE, layout)
        atomic_write(
            backup_dir / "manifest.json",
            json_text({**manifest, "created_at": _now()}),
        )
    except OSError:
        _remove_tree(backup_dir)
        raise
    return backup_dir


def _same_manifest(existing: Mapping[str, object], expected: Mapping[str, object]) -> bool:
    return existing.get("version") == expected["version"] and existing.get("files") == expected["files"]


def _backup_bytes_match(backup_dir: Path, model: bytes, layout: bytes | None) -> bool:
    """复用备份前核对实际字节，manifest 被篡改时不能冒充有效备份。"""
    try:
        if (backup_dir / "files" / MODEL_FILE).read_bytes() != model:
            return False
        stored_layout = backup_dir / "files" / LAYOUT_FILE
        if layout is None:
            return not stored_layout.exists()
        return stored_layout.read_bytes() == layout
    except OSError:
        return False


def _read_manifest(backup_dir: Path) -> Mapping[str, object] | None:
    try:
        data = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _restore(root: Path, model: bytes, layout: bytes | None) -> None:
    _write_bytes(root / MODEL_FILE, model)
    layout_path = root / LAYOUT_FILE
    if layout is None:
        layout_path.unlink(missing_ok=True)
    else:
        _write_bytes(layout_path, layout)


def _restore_with_report(root: Path, model: bytes, layout: bytes | None) -> Diagnostic | None:
    try:
        _restore(root, model, layout)
    except OSError as error:
        return _diagnostic(
            "restore-failed",
            f"回滚原文件失败：{error}",
            "立即从 .efw/backups 手工恢复；原文件可能处于半迁移状态",
        )
    return None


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


def _remove_tree(path: Path) -> None:
    for item in sorted(path.rglob("*"), reverse=True):
        if item.is_file():
            item.unlink(missing_ok=True)
        else:
            item.rmdir()
    path.rmdir()


def _record_path(root: Path, operation_id: str) -> Path:
    return root / RECORD_ROOT / f"{operation_id}.json"


def _read_record(root: Path, operation_id: str) -> Mapping[str, object] | None:
    try:
        data = json.loads(_record_path(root, operation_id).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
