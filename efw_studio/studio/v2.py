"""Studio v2 适配层：能力、迁移与只读检查；不复制编译器或迁移器逻辑。"""
from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.api import Diagnostic
from efw_studio.compiler.pipeline import check_project
from efw_studio.fsutil import ServiceError, json_text
from efw_studio.migration.apply import apply_migration
from efw_studio.migration.dryrun import plan_migration
from efw_studio.project import project_root
from efw_studio.studio.layout import validate_for_save
from efw_studio.studio.transaction import FileWrite, TransactionError, write_files

API_VERSION = 2
STUDIO_V2_METHODS = (
    "service.capabilities",
    "project.migrate.preview",
    "project.migrate.commit",
    "blueprint.check",
    "blueprint.save",
    "blueprint.connection.check",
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


def connection_check(
    path: str,
    from_node: str,
    from_port: str,
    to_node: str,
    to_port: str,
    channel: str | None = None,
    model: Mapping[str, object] | None = None,
    id: str | None = None,
) -> dict:
    """校验候选连线：只返回相对基线新增的诊断，不写盘。"""
    root = _root(path)
    if _version(_model(root)) != 2:
        raise ServiceError("NEEDS_MIGRATION", "该工程仍是 v1：请先迁移到 v2")
    for name, value in (
        ("from_node", from_node),
        ("from_port", from_port),
        ("to_node", to_node),
        ("to_port", to_port),
    ):
        if not isinstance(value, str) or not value:
            raise ServiceError("BAD_PARAMS", f"{name} 不能为空")
    if channel is not None and channel not in ("event", "data"):
        raise ServiceError("BAD_PARAMS", "channel 只能是 event 或 data")
    link_id = "candidate" if id is None else id
    if not isinstance(link_id, str) or not link_id:
        raise ServiceError("BAD_PARAMS", "id 不能为空")

    if model is None:
        base = _model(root)
    else:
        if not isinstance(model, Mapping):
            raise ServiceError("BAD_PARAMS", "model 必须是 JSON 对象")
        if _version(model) != 2:
            raise ServiceError("BAD_PARAMS", "model.version 必须是 2")
        base = copy.deepcopy(dict(model))

    snapshot = _load_snapshot(root)
    baseline = check_project(replace(snapshot, model=base))
    from_port_meta = _resolved_port(baseline.graph, from_node, from_port, "outputs")
    to_port_meta = _resolved_port(baseline.graph, to_node, to_port, "inputs")
    chosen = channel or _port_channel(from_port_meta) or _port_channel(to_port_meta) or "event"
    link: dict[str, object] = {
        "id": link_id,
        "kind": "connection",
        "channel": chosen,
        "from": {"node": from_node, "port": from_port},
        "to": {"node": to_node, "port": to_port},
    }
    if chosen == "data":
        link["read"] = "current"

    candidate_model = copy.deepcopy(base)
    links = candidate_model.get("links")
    candidate_model["links"] = [*(links if isinstance(links, list) else []), link]
    candidate = check_project(replace(snapshot, model=candidate_model))

    baseline_ids = {item.id for item in baseline.diagnostics}
    introduced = [item for item in candidate.diagnostics if item.id not in baseline_ids]
    return {
        "api_version": API_VERSION,
        "model_version": 2,
        "ok": not any(item.level == "error" for item in introduced),
        "channel": chosen,
        "link": link,
        "from": from_port_meta,
        "to": to_port_meta,
        "diagnostics": [_diagnostic(item) for item in introduced],
    }


def _resolved_port(graph, node_id: str, port: str, direction: str) -> dict | None:
    if graph is None:
        return None
    for node in graph.nodes:
        if node.get("id") != node_id:
            continue
        for item in node.get(direction) or ():
            if item.get("name") == port:
                return dict(item)
    return None


def _port_channel(port: Mapping[str, object] | None) -> str | None:
    value = port.get("channel") if port else None
    return value if value in ("event", "data") else None


def blueprint_save(
    path: str,
    operation_id: str,
    model: Mapping[str, object],
    revisions: Mapping[str, object],
    layout: Mapping[str, object] | None = None,
) -> dict:
    """可恢复地保存 v2 模型与布局；分析失败不回滚已保存文件。"""
    root = _root(path)
    disk_version = _version(_model(root))
    if disk_version != 2:
        raise ServiceError("NEEDS_MIGRATION", "该工程仍是 v1：请先迁移到 v2")
    if not isinstance(model, Mapping):
        raise ServiceError("BAD_PARAMS", "model 必须是 JSON 对象")
    if not isinstance(revisions, Mapping) or not isinstance(revisions.get("model"), str):
        raise ServiceError("BAD_PARAMS", "revisions.model 必须是字符串")
    if model.get("version") != 2:
        raise ServiceError("BAD_PARAMS", "保存的 model.version 必须是 2")
    writes = [FileWrite("efw.json", _encode(model), revisions["model"])]
    if layout is not None:
        if not isinstance(layout, Mapping):
            raise ServiceError("BAD_PARAMS", "layout 必须是 JSON 对象")
        layout_revision = revisions.get("layout")
        if not isinstance(layout_revision, str):
            raise ServiceError("BAD_PARAMS", "写入 layout 时必须提供 revisions.layout")
        try:
            checked_layout = validate_for_save(layout, model)
        except ValueError as error:
            raise ServiceError("BAD_PARAMS", str(error)) from error
        writes.append(FileWrite("layout.json", _encode(checked_layout), layout_revision))
    try:
        result = write_files(
            root,
            operation_id=operation_id,
            method="blueprint.save",
            payload={"model": model, "layout": layout, "revisions": dict(revisions)},
            writes=writes,
        )
    except TransactionError as error:
        raise ServiceError(error.code, str(error)) from error

    analysis = None
    analysis_error = None
    try:
        analysis = blueprint_check(str(root))
    except ServiceError as error:
        analysis_error = {"code": error.code, "message": str(error)}
    return {
        "saved": True,
        "operation_id": operation_id,
        "revisions": dict(result.revisions),
        "analysis": analysis,
        "replayed": result.replayed,
        **({"analysis_error": analysis_error} if analysis_error else {}),
    }


def _encode(value: object) -> bytes:
    try:
        return json_text(value).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ServiceError("BAD_PARAMS", f"保存内容无法序列化：{error}") from error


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
        "line": item.location.line,
        "col": item.location.col,
        "reason": item.reason,
        "subject": item.subject,
    }
