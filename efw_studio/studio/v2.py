"""Studio v2 适配层：能力、迁移与只读检查；不复制编译器或迁移器逻辑。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.api import Diagnostic
from efw_studio.compiler.pipeline import check_project
from efw_studio.fsutil import ServiceError
from efw_studio.migration.apply import apply_migration
from efw_studio.migration.dryrun import plan_migration
from efw_studio.project import project_root

API_VERSION = 2
STUDIO_V2_METHODS = (
    "service.capabilities",
    "project.migrate.preview",
    "project.migrate.commit",
    "blueprint.check",
    "generate.v2.preview",
    "generate.v2.commit",
)


def capabilities() -> dict:
    return {
        "api_version": API_VERSION,
        "project_versions": [1, 2],
        "migration": True,
        "v2_generate": True,
        "methods": list(STUDIO_V2_METHODS),
    }


def migrate_preview(
    path: str,
    context: Mapping[str, object] | None = None,
    defines: Mapping[str, object] | list[str] | None = None,
) -> dict:
    report = plan_migration(_root(path), context=context, defines=_defines(defines))
    payload = report.as_dict()
    payload["model_version"] = report.source_version
    return payload


def migrate_commit(
    path: str,
    token: str,
    operation_id: str,
    context: Mapping[str, object] | None = None,
    defines: Mapping[str, object] | list[str] | None = None,
) -> dict:
    if not isinstance(token, str) or not token:
        raise ServiceError("BAD_PARAMS", "token 不能为空")
    if not isinstance(operation_id, str) or not operation_id:
        raise ServiceError("BAD_PARAMS", "operation_id 不能为空")
    report = apply_migration(
        _root(path),
        token=token,
        operation_id=operation_id,
        context=context,
        defines=_defines(defines),
    )
    return report.as_dict()


def blueprint_check(path: str) -> dict:
    root = _root(path)
    model = _model(root)
    version = _version(model)
    if version != 2:
        raise ServiceError(
            "NEEDS_MIGRATION",
            "该工程仍是 v1：请先通过 project.migrate.preview/commit 迁移到 v2",
        )
    storage = _load_snapshot(root)
    checked = check_project(storage)
    return {
        "api_version": API_VERSION,
        "model_version": 2,
        "ok": checked.ok,
        "input_fingerprint": checked.input_fingerprint,
        "semantic_hash": checked.semantic_hash,
        "request_hash": checked.request_hash,
        "diagnostics": [_diagnostic(item) for item in checked.diagnostics],
        "resolved": checked.graph.as_dict() if checked.graph is not None else None,
        "plan": checked.plan,
    }


def _root(path: str) -> Path:
    if not isinstance(path, str) or not path.strip():
        raise ServiceError("BAD_PARAMS", "path 不能为空")
    root = project_root(path)
    if not (root / "efw.json").is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    return root


def _model(root: Path) -> dict:
    try:
        model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ServiceError("BAD_MODEL", f"efw.json 无法读取：{error}") from error
    if not isinstance(model, dict):
        raise ServiceError("BAD_MODEL", "efw.json 顶层必须是对象")
    return model


def _version(model: Mapping[str, object]) -> int | str | None:
    version = model.get("version")
    if isinstance(version, int) and not isinstance(version, bool):
        return version
    return version if isinstance(version, str) else None


def _defines(values: Mapping[str, object] | list[str] | None) -> tuple[tuple[str, str], ...]:
    if values is None:
        return ()
    if isinstance(values, Mapping):
        return tuple((str(name), "" if value is None else str(value)) for name, value in values.items())
    if isinstance(values, list):
        result: list[tuple[str, str]] = []
        for item in values:
            if not isinstance(item, str) or not item:
                raise ServiceError("BAD_PARAMS", "defines 必须是 NAME=VALUE 字符串列表")
            name, _, value = item.partition("=")
            if not name:
                raise ServiceError("BAD_PARAMS", f"无效宏定义：{item}")
            result.append((name, value))
        return tuple(result)
    raise ServiceError("BAD_PARAMS", "defines 必须是对象或字符串列表")


def _load_snapshot(root: Path):
    from efw_studio.cli import load_snapshot

    try:
        return load_snapshot(root)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise ServiceError("BAD_MODEL", f"无法读取工程：{error}") from error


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
        "port": item.location.port,
        "line": item.location.line,
        "col": item.location.col,
        "reason": item.reason,
        "subject": item.subject,
    }
