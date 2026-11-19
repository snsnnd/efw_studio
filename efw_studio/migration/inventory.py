"""真实样本盘点：扫描 efw.json / efw.project.json 并汇总迁移能力缺口。

盘点只读，不修改任何工程；结果用于决定迁移前还需要补哪些能力。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.api import has_error
from efw_studio.compiler.registry import load_registry
from efw_studio.compiler.schema import validate_model
from efw_studio.migration.dryrun import (
    V1_REGISTRY_PATH,
    MigrationInputError,
    plan_migration,
)

SKIP_DIRS = {
    ".git",
    ".venv",
    ".venv-win",
    "node_modules",
    "dist",
    "__pycache__",
    ".efw",
    "generated",
    "CMakeFiles",
    ".tools",
    ".audit",
    ".screenshots",
}


def scan_inventory(root: Path) -> dict:
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise MigrationInputError(f"盘点根目录不存在：{root}")

    v2_registry, _ = load_registry()
    v2_types = set(v2_registry.ids())
    v1_registry = _load_v1_registry()
    blueprints: list[dict] = []
    cli_projects: list[dict] = []
    seen_dirs: set[Path] = set()

    for model_path in _walk_named(root, "efw.json"):
        directory = model_path.parent
        seen_dirs.add(directory)
        blueprints.append(_inspect_blueprint(model_path, root, v2_types, v1_registry))
    for model_path in _walk_named(root, "efw.project.json"):
        directory = model_path.parent
        if directory in seen_dirs:
            continue
        cli_projects.append(
            {
                "path": _relative(directory, root),
                "model": _relative(model_path, root),
                "kind": "cli-project",
                "note": "efw.project.json 属于 CLI v1 模型，不是蓝图；不计入蓝图迁移",
            }
        )

    reasons: dict[str, int] = {}
    for item in blueprints:
        for reason, count in item.get("blocker_reasons", {}).items():
            reasons[reason] = reasons.get(reason, 0) + count
    totals = {
        "blueprints": len(blueprints),
        "version_1": sum(1 for item in blueprints if item["version"] == 1),
        "version_2": sum(1 for item in blueprints if item["version"] == 2),
        "invalid": sum(1 for item in blueprints if item["kind"] == "invalid"),
        "ready": sum(1 for item in blueprints if item.get("ready")),
        "ready_nonempty": sum(
            1
            for item in blueprints
            if item.get("ready") and not (item.get("capabilities") or {}).get("components") == 0
        ),
        "blockers": sum(item.get("blockers", 0) for item in blueprints),
        "warnings": sum(item.get("warnings", 0) for item in blueprints),
        "cli_projects": len(cli_projects),
        "blocker_reasons": {key: reasons[key] for key in sorted(reasons)},
    }
    return {
        "root": root.as_posix(),
        "totals": totals,
        "blueprints": blueprints,
        "cli_projects": cli_projects,
    }


def _inspect_blueprint(
    model_path: Path, root: Path, v2_types: set[str], v1_registry: Mapping[str, object]
) -> dict:
    directory = model_path.parent
    base = {"path": _relative(directory, root), "model": _relative(model_path, root)}
    try:
        model = json.loads(model_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return {**base, "kind": "invalid", "version": None, "ready": False, "error": str(error)}
    if not isinstance(model, Mapping):
        return {**base, "kind": "invalid", "version": None, "ready": False, "error": "顶层不是对象"}

    version = model.get("version")
    capabilities = _capabilities(model, v2_types, v1_registry)
    if version == 2:
        diagnostics = validate_model(model)
        return {
            **base,
            "kind": "blueprint-v2",
            "version": 2,
            "empty": capabilities["components"] == 0,
            "ready": not has_error(diagnostics),
            "blockers": sum(1 for item in diagnostics if item.level == "error"),
            "warnings": sum(1 for item in diagnostics if item.level == "warn"),
            "blocker_reasons": _reason_counts(diagnostics),
            "diagnostics": [_diagnostic(item) for item in diagnostics],
            "capabilities": capabilities,
        }
    if version != 1:
        return {
            **base,
            "kind": "invalid",
            "version": version,
            "ready": False,
            "error": f"不支持的模型版本：{version!r}",
            "capabilities": capabilities,
        }

    try:
        report = plan_migration(directory)
    except MigrationInputError as error:
        return {**base, "kind": "invalid", "version": 1, "ready": False, "error": str(error)}
    return {
        **base,
        "kind": "blueprint-v1",
        "version": 1,
        "empty": capabilities["components"] == 0,
        "ready": report.ready,
        "blockers": len(report.blockers),
        "warnings": len(report.warnings),
        "blocker_reasons": _reason_counts(report.blockers),
        "counts": dict(report.counts),
        "capabilities": capabilities,
        "token": report.token,
        "diagnostics": [_diagnostic(item) for item in report.diagnostics],
    }


def _capabilities(
    model: Mapping[str, object], v2_types: set[str], v1_registry: Mapping[str, object]
) -> dict:
    components = [item for item in model.get("components") or () if isinstance(item, Mapping)]
    links = [item for item in model.get("links") or () if isinstance(item, Mapping)]
    registry_components = v1_registry.get("components")
    registry_components = registry_components if isinstance(registry_components, Mapping) else {}
    types = [str(item.get("type")) for item in components if isinstance(item.get("type"), str)]

    record_topics = 0
    record_nodes = 0
    topics = 0
    context_candidates = 0
    empty_bindings = 0
    for component in components:
        type_id = component.get("type")
        props = component.get("props")
        props = props if isinstance(props, Mapping) else {}
        if type_id == "event.topic":
            topics += 1
        payload_type = props.get("payload_type")
        if isinstance(payload_type, str) and payload_type.startswith("record"):
            if type_id == "event.topic":
                record_topics += 1
            elif type_id in ("event.publisher", "event.subscriber"):
                record_nodes += 1
        behavior = registry_components.get(type_id)
        behavior = behavior if isinstance(behavior, Mapping) else {}
        contract = behavior.get("function_binding")
        if isinstance(contract, Mapping):
            property_name = contract.get("property")
            function = props.get(property_name) if isinstance(property_name, str) else None
            if not isinstance(function, str) or not function:
                empty_bindings += 1
            elif contract.get("context") == "first_record_pointer":
                context_candidates += 1

    legacy = {
        field: len(model[field])
        for field in ("flows", "signals", "events", "machines")
        if isinstance(model.get(field), list) and model[field]
    }
    unsupported = sorted({type_id for type_id in types if type_id not in v2_types})
    return {
        "components": len(components),
        "links": len(links),
        "modules": sum(1 for item in components if item.get("type") == "module"),
        "tick_tasks": sum(1 for item in components if item.get("type") == "task.tick"),
        "init_tasks": sum(1 for item in components if item.get("type") == "task.init"),
        "topics": topics,
        "record_topics": record_topics,
        "record_nodes": record_nodes,
        "state_nodes": sum(1 for item in components if item.get("type") in ("state.state", "state.branch")),
        "context_candidates": context_candidates,
        "empty_bindings": empty_bindings,
        "legacy_fields": legacy,
        "unsupported_types": unsupported,
    }


def _walk_named(root: Path, name: str):
    for current, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            item
            for item in dirnames
            if item not in SKIP_DIRS and not item.startswith("build")
        )
        if name in filenames:
            yield Path(current) / name


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _load_v1_registry() -> Mapping[str, object]:
    try:
        data = json.loads(V1_REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, Mapping) else {}


def _reason_counts(diagnostics) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in diagnostics:
        if item.level != "error":
            continue
        counts[item.reason] = counts.get(item.reason, 0) + 1
    return {key: counts[key] for key in sorted(counts)}


def _diagnostic(item) -> dict:
    return {
        "code": item.code,
        "level": item.level,
        "phase": item.phase,
        "reason": item.reason,
        "message": item.message,
        "file": item.location.file,
        "json_pointer": item.location.json_pointer,
        "node_id": item.location.node_id,
    }
