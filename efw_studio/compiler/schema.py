"""JSON Schema 结构校验与诊断映射（§21.2）。

职责边界：只回答"结构是否合法"。图语义（端口、绑定、所有权、能力）由 resolve/
validate 负责；本模块不推导端口、不读源码、不写文件。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Mapping

from jsonschema import Draft202012Validator

from efw_studio.compiler.api import (
    EFW0100,
    EFW0101,
    EFW0102,
    Diagnostic,
    DiagnosticLocation,
    sort_diagnostics,
)
from efw_studio.compiler.canonical import MAX_SAFE_INTEGER

SCHEMA_ROOT = Path(__file__).resolve().parents[2] / "schemas"
MODEL_FILE = "efw.json"
IR_FILE = "generated/blueprint.ir.json"
PLAN_FILE = "generated/schedule.json"


@lru_cache(maxsize=None)
def load_schema(name: str) -> dict:
    path = SCHEMA_ROOT / f"{name}.schema.json"
    if not path.is_file():
        raise FileNotFoundError(f"缺少 schema：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def validator_for(name: str) -> Draft202012Validator:
    return Draft202012Validator(load_schema(name))


def format_pointer(path: Iterable[object]) -> str:
    """RFC 6901 JSON Pointer；根为保留的 "/" 便于 UI 定位。"""
    parts = list(path)
    if not parts:
        return "/"
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _subject_and_location(model: object, pointer: str) -> tuple[str, DiagnosticLocation]:
    node_id = None
    link_id = None
    if isinstance(model, Mapping):
        parts = [part for part in pointer.split("/") if part]
        if len(parts) >= 2 and parts[0] in ("components", "links"):
            records = model.get(parts[0])
            index = int(parts[1]) if parts[1].isdigit() else -1
            if isinstance(records, list) and 0 <= index < len(records):
                record = records[index]
                if isinstance(record, Mapping) and isinstance(record.get("id"), str):
                    if parts[0] == "components":
                        node_id = record["id"]
                    else:
                        link_id = record["id"]
    subject = f"component:{node_id}" if node_id else (f"link:{link_id}" if link_id else f"pointer:{pointer}")
    location = DiagnosticLocation(
        file=MODEL_FILE, json_pointer=pointer, node_id=node_id, link_id=link_id
    )
    return subject, location


def _hint(validator: str, message: str) -> str:
    if validator == "additionalProperties":
        return "删除未知字段；非执行元数据只能放在 extensions 的「组织.用途」命名空间下"
    if validator == "required":
        return "补齐必填字段后再检查"
    if validator in ("const", "enum"):
        return "按 schema 允许值修正；版本不匹配时先迁移模型"
    if validator == "pattern":
        return "按 schema 的命名/路径规则修正，不要依赖编译器猜测"
    if validator == "type":
        return "按 schema 声明类型修正该字段"
    if validator in ("minimum", "maximum", "maxItems", "minItems", "uniqueItems"):
        return "按 schema 范围/数量约束修正该字段"
    return "按 schema 修正该字段；检查不通过时不生成产物"


def _number_issues(value: object, pointer: str = "") -> list[tuple[str, str, str]]:
    """所有请求数字必须 finite，整数限安全范围（§23.8）。"""
    issues: list[tuple[str, str, str]] = []
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return issues
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return [(pointer or "/", "number-not-finite", "数字必须 finite")]
        return issues
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            return [(pointer or "/", "integer-not-safe", "整数超出安全范围 ±(2^53-1)")]
        return issues
    if isinstance(value, Mapping):
        for key, item in value.items():
            issues.extend(_number_issues(item, f"{pointer}/{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            issues.extend(_number_issues(item, f"{pointer}/{index}"))
    return issues


def _unexpected_keys(error) -> list[str]:
    """additionalProperties 错误的定位补正：jsonschema 只给到所在对象。"""
    subschema = error.schema if isinstance(error.schema, Mapping) else {}
    allowed = set(subschema.get("properties", {}))
    instance = error.instance
    if not isinstance(instance, Mapping) or not allowed:
        return []
    return sorted(set(instance) - allowed)


def validate_model(model: object) -> tuple[Diagnostic, ...]:
    """结构校验：返回排序后的诊断；空 tuple 表示结构合法。"""
    if not isinstance(model, Mapping):
        return (
            Diagnostic(
                code=EFW0101,
                level="error",
                phase="schema",
                message="模型必须是 JSON 对象",
                hint="efw.json 根节点必须是对象",
                location=DiagnosticLocation(file=MODEL_FILE, json_pointer="/"),
                subject="pointer:/",
                reason="model-not-object",
            ),
        )

    version = model.get("version")
    if version is not None and version != 2:
        return (
            Diagnostic(
                code=EFW0100,
                level="error",
                phase="schema",
                message=f"模型版本不支持：{version!r}",
                hint="先显式迁移到 version 2；检查不会按旧结构继续解释",
                location=DiagnosticLocation(
                    file=MODEL_FILE, json_pointer="/version", node_id=None
                ),
                subject="pointer:/version",
                reason="unsupported-version",
            ),
        )

    diagnostics: list[Diagnostic] = []
    for pointer, reason, message in _number_issues(model):
        subject, location = _subject_and_location(model, pointer)
        diagnostics.append(
            Diagnostic(
                code=EFW0101,
                level="error",
                phase="schema",
                message=message,
                hint="改为有限数值；NaN/Infinity 与超安全范围整数不是合法模型值",
                location=location,
                subject=subject,
                reason=reason,
            )
        )
    for error in validator_for("blueprint-v2").iter_errors(model):
        pointer = format_pointer(error.absolute_path)
        is_unknown_field = error.validator == "additionalProperties"
        if is_unknown_field:
            for key in _unexpected_keys(error) or [""]:
                key_pointer = f"{pointer.rstrip('/')}/{key}" if key else pointer
                subject, location = _subject_and_location(model, key_pointer)
                diagnostics.append(
                    Diagnostic(
                        code=EFW0102,
                        level="error",
                        phase="schema",
                        message=f"未知执行字段：{key}" if key else error.message,
                        hint=_hint(error.validator, error.message),
                        location=location,
                        subject=subject,
                        reason=str(error.validator),
                    )
                )
            continue
        subject, location = _subject_and_location(model, pointer)
        diagnostics.append(
            Diagnostic(
                code=EFW0101,
                level="error",
                phase="schema",
                message=error.message,
                hint=_hint(error.validator, error.message),
                location=location,
                subject=subject,
                reason=str(error.validator),
            )
        )
    return tuple(sort_diagnostics(diagnostics))


def _validate_closed(
    schema_name: str, document: object, file: str, label: str
) -> tuple[Diagnostic, ...]:
    diagnostics: list[Diagnostic] = []
    for error in validator_for(schema_name).iter_errors(document):
        pointer = format_pointer(error.absolute_path)
        if error.validator == "additionalProperties":
            for key in _unexpected_keys(error) or [""]:
                key_pointer = f"{pointer.rstrip('/')}/{key}" if key else pointer
                diagnostics.append(
                    Diagnostic(
                        code=EFW0101,
                        level="error",
                        phase="schema",
                        message=f"{label}含未知字段：{key}" if key else error.message,
                        hint=_hint(error.validator, error.message),
                        location=DiagnosticLocation(file=file, json_pointer=key_pointer),
                        subject=f"pointer:{key_pointer}",
                        reason=str(error.validator),
                    )
                )
            continue
        diagnostics.append(
            Diagnostic(
                code=EFW0101,
                level="error",
                phase="schema",
                message=error.message,
                hint=_hint(error.validator, error.message),
                location=DiagnosticLocation(file=file, json_pointer=pointer),
                subject=f"pointer:{pointer}",
                reason=str(error.validator),
            )
        )
    return tuple(sort_diagnostics(diagnostics))


def validate_resolved_graph(graph: object) -> tuple[Diagnostic, ...]:
    """IR 结构校验：保证 ResolvedGraphView 仍是 §23.4 的闭合结构。"""
    return _validate_closed("blueprint-ir", graph, IR_FILE, "IR ")


def validate_execution_plan(plan: object) -> tuple[Diagnostic, ...]:
    """执行计划结构校验：保证 ExecutionPlanView 仍是 §23.4 的闭合结构。"""
    return _validate_closed("schedule", plan, PLAN_FILE, "执行计划")
