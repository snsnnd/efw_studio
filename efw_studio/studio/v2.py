"""Studio v2 适配层：能力、只读检查与连线校验；不复制编译器逻辑。"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.api import Diagnostic
from efw_studio.compiler.pipeline import check_project
from efw_studio.compiler.registry import load_registry
from efw_studio.compiler.resolve import resolve_editor, validate_editor_connection
from efw_studio.fsutil import ServiceError, json_text
from efw_studio.project import project_root
from efw_studio.protocol import V2_METHODS
from efw_studio.studio.layout import validate_for_save
from efw_studio.studio.transaction import FileWrite, TransactionError, request_digest, write_files
from efw_studio.studio.blueprint_ops import apply_operations

API_VERSION = 2
STUDIO_V2_METHODS = V2_METHODS


def capabilities() -> dict:
    return {
        "api_version": API_VERSION,
        "project_versions": [2],
        "v2_generate": True,
        "methods": list(STUDIO_V2_METHODS),
    }


def blueprint_check(path: str) -> dict:
    root = _root(path)
    model = _model(root)
    version = _version(model)
    if version != 2:
        raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
    storage = _load_snapshot(root)
    checked = check_project(storage)
    return {
        "api_version": API_VERSION,
        "ok": checked.ok,
        "input_fingerprint": checked.input_fingerprint,
        "semantic_hash": checked.semantic_hash,
        "request_hash": checked.request_hash,
        "diagnostics": [_diagnostic(item) for item in checked.diagnostics],
        "resolved": checked.graph.as_dict() if checked.graph is not None else None,
        "plan": checked.plan,
    }


def blueprint_resolve(path: str, model: Mapping[str, object]) -> dict:
    root = _root(path)
    if _version(_model(root)) != 2:
        raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
    if not isinstance(model, Mapping) or _version(model) != 2:
        raise ServiceError("BAD_PARAMS", "model 必须是 version=2 的 JSON 对象")
    registry, issues = load_registry(project_root=root)
    result = resolve_editor(model, registry)
    return {
        "api_version": API_VERSION,
        "resolved": {"nodes": list(result.graph.nodes)},
        "issues": [_diagnostic(item) for item in (*issues, *result.diagnostics)],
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
    """只校验候选连线的局部约束，不检查完整工程或写盘。"""
    root = _root(path)
    if _version(_model(root)) != 2:
        raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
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

    registry, registry_issues = load_registry(project_root=root)
    baseline = resolve_editor(base, registry)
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

    introduced = [*registry_issues, *validate_editor_connection(base, registry, link)]
    return {
        "api_version": API_VERSION,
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


def blueprint_apply(
    path: str,
    operation_id: str,
    operations: object,
    revisions: Mapping[str, object],
) -> dict:
    """Apply stable model operations and commit model/layout atomically."""
    root = _root(path)
    if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]{0,63}", operation_id):
        raise ServiceError("BAD_PARAMS", "operation_id 非法：使用 1–64 位字母、数字、点、下划线或连字符")
    if not isinstance(revisions, Mapping) or not isinstance(revisions.get("model"), str):
        raise ServiceError("BAD_PARAMS", "revisions.model 必须是字符串")
    payload = {"operations": operations, "revisions": dict(revisions)}
    payload_hash = request_digest("blueprint.apply", payload)
    record_path = root / ".efw" / "operations" / f"{operation_id}.json"
    existing = _read_operation_record(record_path)
    if existing is not None:
        if existing.get("method") != "blueprint.apply" or existing.get("payload_digest") != payload_hash:
            raise ServiceError("CONFLICT", "operation_id 已用于另一组蓝图操作")
        state = existing.get("state")
        if state == "committed":
            result = existing.get("result")
            saved = result if isinstance(result, Mapping) else {}
            return {
                "saved": True,
                "operation_id": operation_id,
                "revisions": dict(saved.get("revisions") or {}),
                "replayed": True,
                "changed": True,
                "applied": [],
                "removed": [],
                "model": _model(root),
                "layout": _current_layout(root),
            }
        if state in ("prepared", "committing"):
            raise ServiceError("TRANSACTION_PENDING", "上次蓝图操作未完成，请检查 operation 记录后重试")
        error = existing.get("error")
        message = error.get("message") if isinstance(error, Mapping) else "上次蓝图操作已失败"
        raise ServiceError(str(error.get("code", "CONFLICT")) if isinstance(error, Mapping) else "CONFLICT", str(message))

    model = _model(root)
    layout = _read_layout(root)
    patched = apply_operations(model, layout if isinstance(layout, Mapping) else None, operations)
    if not patched["changed_model"] and not patched["changed_layout"]:
        raise ServiceError("BAD_PARAMS", "蓝图操作没有产生变化")

    writes: list[FileWrite] = []
    if patched["changed_model"]:
        writes.append(FileWrite("efw.json", _encode(patched["model"]), revisions["model"]))
    if patched["changed_layout"]:
        layout_revision = revisions.get("layout")
        if not isinstance(layout_revision, str):
            raise ServiceError("BAD_PARAMS", "修改布局时必须提供 revisions.layout")
        try:
            checked_layout = validate_for_save(patched["layout"], patched["model"])
        except ValueError as error:
            raise ServiceError("BAD_PARAMS", str(error)) from error
        writes.append(FileWrite("layout.json", _encode(checked_layout), layout_revision))

    try:
        result = write_files(
            root,
            operation_id=operation_id,
            method="blueprint.apply",
            payload=payload,
            writes=writes,
        )
    except TransactionError as error:
        raise ServiceError(error.code, str(error)) from error
    return {
        "saved": True,
        "operation_id": operation_id,
        "revisions": dict(result.revisions),
        "replayed": result.replayed,
        "changed": True,
        "applied": patched["applied"],
        "removed": patched["removed"],
        "model": patched["model"],
        "layout": checked_layout if patched["changed_layout"] else _current_layout(root),
    }


def _read_operation_record(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def blueprint_save(
    path: str,
    operation_id: str,
    model: Mapping[str, object],
    revisions: Mapping[str, object],
    layout: Mapping[str, object] | None = None,
) -> dict:
    """可恢复地保存 v2 草稿与布局，不进行语义检查。"""
    root = _root(path)
    disk_version = _version(_model(root))
    if disk_version != 2:
        raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
    if not isinstance(model, Mapping):
        raise ServiceError("BAD_PARAMS", "model 必须是 JSON 对象")
    if not isinstance(revisions, Mapping) or not isinstance(revisions.get("model"), str):
        raise ServiceError("BAD_PARAMS", "revisions.model 必须是字符串")
    if model.get("version") != 2:
        raise ServiceError("BAD_PARAMS", "保存的 model.version 必须是 2")
    disk_model = _model(root)
    writes = [FileWrite(
        "efw.json",
        _encode(model) if not _same_json(disk_model, model) else (root / "efw.json").read_bytes(),
        revisions["model"],
    )]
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
        layout_path = root / "layout.json"
        writes.append(FileWrite(
            "layout.json",
            layout_path.read_bytes()
            if _same_json(_read_layout(root), checked_layout) and layout_path.is_file()
            else _encode(checked_layout),
            layout_revision,
        ))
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

    return {
        "saved": True,
        "operation_id": operation_id,
        "revisions": dict(result.revisions),
        "replayed": result.replayed,
    }


def _same_json(current: object, next_value: object) -> bool:
    """JSON 语义相等；不因 JS 把 0.0 序列化成 0 而重写未变化的模型。"""
    if isinstance(current, bool) or isinstance(next_value, bool):
        return isinstance(current, bool) and isinstance(next_value, bool) and current == next_value
    if isinstance(current, (int, float)) and isinstance(next_value, (int, float)):
        return current == next_value
    if isinstance(current, Mapping) and isinstance(next_value, Mapping):
        return set(current) == set(next_value) and all(
            _same_json(current[key], next_value[key]) for key in current
        )
    if isinstance(current, list) and isinstance(next_value, list):
        return len(current) == len(next_value) and all(
            _same_json(left, right) for left, right in zip(current, next_value)
        )
    return current == next_value


def _read_layout(root: Path) -> object:
    try:
        return json.loads((root / "layout.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _current_layout(root: Path) -> dict:
    value = _read_layout(root)
    return dict(value) if isinstance(value, Mapping) else {"version": 1, "nodes": {}, "views": {}}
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


def _load_snapshot(root: Path):
    from efw_studio.project_session import load_snapshot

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
