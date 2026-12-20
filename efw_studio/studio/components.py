"""工程组件注册表：列出、保存、删除并管理受信任实现引用。

工程组件可声明 adapter/preset，或引用已注册的 EFW algorithm 实现；不能注入任意代码。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from efw_studio.compiler.registry import (
    PROJECT_REGISTRY_DIR,
    load_registry,
)
from efw_studio.compiler.schema import validator_for
from efw_studio.fsutil import ServiceError, atomic_write, json_text, revision_of, safe_path
from efw_studio.project import project_root
from efw_studio.project_session import load_snapshot


def _root(path: str) -> Path:
    if not isinstance(path, str) or not path.strip():
        raise ServiceError("BAD_PARAMS", "path 不能为空")
    root = project_root(path)
    if not (root / "efw.json").is_file():
        raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
    return root


def _project_ids(root: Path) -> set[str]:
    directory = root / PROJECT_REGISTRY_DIR
    if not directory.is_dir():
        return set()
    identifiers: set[str] = set()
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            identifiers.add(data["id"])
    return identifiers


def _project_revisions(root: Path) -> dict[str, str]:
    directory = root / PROJECT_REGISTRY_DIR
    if not directory.is_dir():
        return {}
    revisions: dict[str, str] = {}
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            identifier = data.get("id") if isinstance(data, dict) else None
            if isinstance(identifier, str):
                revisions[identifier] = revision_of(path.read_bytes())
        except (OSError, ValueError):
            continue
    return revisions


def _diagnostic(item) -> dict:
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


def _component_view(component, builtin: bool, revision: str | None = None) -> dict:
    payload = {
        "version": 1,
        "id": component.id,
        "role": component.role,
        "execution_kind": component.execution_kind,
        "label": component.label,
        "category": component.category,
        "description": component.description,
        "port_policy": component.port_policy,
        "inputs": [port.as_dict() for port in component.inputs],
        "outputs": [port.as_dict() for port in component.outputs],
        "props": [prop.as_dict() for prop in component.props],
        "builtin": builtin,
    }
    if revision is not None:
        payload["revision"] = revision
    if component.extends:
        payload["extends"] = component.extends
    if component.implementation:
        payload["implementation"] = component.implementation
    if component.implementation_ref:
        payload["implementation_ref"] = component.implementation_ref
    if component.execution:
        payload["execution"] = dict(component.execution)
    if component.native:
        payload["native"] = component.native
    if component.binding_contract:
        payload["binding_contract"] = component.binding_contract.as_dict()
    return payload


def catalog(path: str) -> dict:
    root = _root(path)
    registry, diagnostics = load_registry(project_root=root)
    project_ids = _project_ids(root)
    project_revisions = _project_revisions(root)
    return {
        "components": [
            _component_view(
                component,
                component.id not in project_ids,
                project_revisions.get(component.id),
            )
            for component in registry.components
        ],
        "diagnostics": [_diagnostic(item) for item in diagnostics],
        "registry_hash": registry.hash,
    }


PROJECT_C_SCALAR_C = {
    "bool": "bool",
    "i8": "int8_t",
    "u8": "uint8_t",
    "i16": "int16_t",
    "u16": "uint16_t",
    "i32": "int32_t",
    "u32": "uint32_t",
    "f32": "float",
}


def _normalize_c_type(value: object) -> str:
    return " ".join(
        token for token in str(value or "").replace("*", " * ").split()
        if token not in {"const", "volatile"}
    )


def _expected_source_type(descriptor: Mapping[str, object], source: Mapping[str, object]) -> str | None:
    kind = source.get("kind")
    name = source.get("name")
    ports_key = "inputs" if kind == "port" else "outputs" if kind == "output" else None
    lookup = source.get("port") if kind == "output" else name
    if ports_key is None or not isinstance(lookup, str):
        return None
    ports = descriptor.get(ports_key)
    if not isinstance(ports, list):
        return None
    for port in ports:
        if isinstance(port, Mapping) and port.get("name") == lookup:
            value_type = port.get("value_type")
            return PROJECT_C_SCALAR_C.get(value_type) if isinstance(value_type, str) else None
    return None


def _check_diagnostic(
    identifier: str,
    code: str,
    message: str,
    hint: str,
    reason: str,
    *,
    file: str = "",
) -> dict:
    return {
        "id": f"component:{identifier}:{reason}",
        "code": code,
        "level": "error",
        "phase": "component",
        "message": message,
        "hint": hint,
        "file": file,
        "json_pointer": "",
        "node_id": identifier,
        "link_id": "",
        "reason": reason,
        "subject": f"component:{identifier}",
    }


def check(path: str, descriptor: Mapping[str, object]) -> dict:
    """只读检查一个尚未保存的工程组件描述符。

    该入口故意不写入 .efw/components，也不改变当前注册表；它使用候选
    描述符构造临时 registry，并对 project_c 的 verified C 入口做源文件归属
    和基本签名检查。完整项目的蓝图检查仍由 blueprint.check 负责。
    """
    root = _root(path)
    if not isinstance(descriptor, Mapping):
        raise ServiceError("BAD_PARAMS", "descriptor 必须是对象")
    identifier = descriptor.get("id")
    if not isinstance(identifier, str) or not identifier:
        raise ServiceError("BAD_PARAMS", "descriptor.id 不能为空")

    schema_errors = list(validator_for("component").iter_errors(descriptor))
    if schema_errors:
        diagnostics = [
            _check_diagnostic(
                identifier,
                "EFW0200",
                f"组件描述符结构非法：{error.message}",
                "按 component.schema.json 修正描述符",
                "descriptor-invalid",
                file=f"{PROJECT_REGISTRY_DIR.as_posix()}/{identifier}.json",
            )
            for error in schema_errors
        ]
        return {"ok": False, "status": "contract-invalid", "diagnostics": diagnostics}

    registry, registry_diagnostics = load_registry(
        project_root=root,
        project_descriptors={identifier: descriptor},
    )
    diagnostics = [_diagnostic(item) for item in registry_diagnostics]
    errors = [item for item in registry_diagnostics if item.level == "error"]
    if errors:
        return {"ok": False, "status": "contract-invalid", "diagnostics": diagnostics}

    execution = descriptor.get("execution")
    if not isinstance(execution, Mapping):
        return {"ok": True, "status": "contract-only", "diagnostics": diagnostics}

    snapshot = load_snapshot(
        root,
        registry_override=registry,
        registry_diagnostics_override=registry_diagnostics,
    )
    diagnostics.extend(_diagnostic(item) for item in snapshot.source_index.diagnostics)
    source_names = {
        item for item in execution.get("sources", ()) if isinstance(item, str)
    }
    entrypoints = execution.get("entrypoints")
    if not isinstance(entrypoints, Mapping):
        return {"ok": False, "status": "implementation-invalid", "diagnostics": diagnostics}

    for phase in ("init", "run", "stop"):
        raw = entrypoints.get(phase)
        if raw is None:
            continue
        function = raw if isinstance(raw, str) else raw.get("function") if isinstance(raw, Mapping) else None
        if not isinstance(function, str) or not function:
            continue
        fact = snapshot.source_index.find_definition(function)
        if fact is None:
            diagnostics.append(_check_diagnostic(
                identifier,
                "EFW0210",
                f"{phase} 入口函数 {function} 没有 verified 定义",
                "在 execution.sources 声明的源码中提供唯一且可证明的 C 定义",
                "function-not-found",
            ))
            continue
        if fact.path not in source_names:
            diagnostics.append(_check_diagnostic(
                identifier,
                "EFW0210",
                f"{phase} 入口函数 {function} 不在组件声明的 project_c 源文件中",
                "让 execution.sources 包含该函数的 verified 定义所在 .c 文件",
                "function-source-mismatch",
                file=fact.path,
            ))
        if isinstance(raw, Mapping):
            args = raw.get("args")
            if isinstance(args, list) and len(args) != len(fact.params):
                diagnostics.append(_check_diagnostic(
                    identifier,
                    "EFW0301",
                    f"{phase} 入口参数数量与函数签名不一致：映射 {len(args)} 个，C 函数有 {len(fact.params)} 个",
                    "让每个 C 参数都有显式来源，且不重复映射",
                    "signature-arity",
                    file=fact.path,
                ))
            if isinstance(args, list):
                for argument in args:
                    if not isinstance(argument, Mapping):
                        continue
                    param = argument.get("param")
                    source = argument.get("source")
                    if not isinstance(param, int) or not isinstance(source, Mapping):
                        continue
                    if not 0 <= param < len(fact.params):
                        continue
                    expected = _expected_source_type(descriptor, source)
                    if expected is not None and _normalize_c_type(fact.params[param]) != expected:
                        diagnostics.append(_check_diagnostic(
                            identifier,
                            "EFW0301",
                            f"{phase} 参数 {param} 类型不匹配：C 函数需要 {fact.params[param]}，来源提供 {expected}",
                            "端口 value_type 必须与 C 形参类型一致，禁止隐式转换",
                            "signature-type",
                            file=fact.path,
                        ))
            returns = raw.get("returns")
            if isinstance(returns, Mapping):
                return_kind = returns.get("kind")
                expected_return = None
                if return_kind == "void":
                    expected_return = "void"
                elif return_kind == "status":
                    expected_return = "efw_status_t"
                elif return_kind == "value":
                    expected_return = _expected_source_type(
                        descriptor,
                        {"kind": "output", "port": returns.get("port")},
                    )
                if expected_return is not None and _normalize_c_type(fact.return_type) != expected_return:
                    diagnostics.append(_check_diagnostic(
                        identifier,
                        "EFW0301",
                        f"{phase} 返回类型不匹配：C 函数返回 {fact.return_type}，契约需要 {expected_return}",
                        "让 returns.kind/port 与 C 函数返回类型保持一致",
                        "signature-return-type",
                        file=fact.path,
                    ))

    has_error = any(item.get("level") == "error" for item in diagnostics)
    return {
        "ok": not has_error,
        "status": "implementation-invalid" if has_error else "implementation-ready",
        "diagnostics": diagnostics,
    }


def save(path: str, descriptor: Mapping[str, object], revision: str | None = None) -> dict:
    root = _root(path)
    if not isinstance(descriptor, Mapping):
        raise ServiceError("BAD_PARAMS", "descriptor 必须是对象")
    errors = list(validator_for("component").iter_errors(descriptor))
    if errors:
        raise ServiceError("BAD_PARAMS", "；".join(error.message for error in errors))
    identifier = descriptor.get("id")
    if not isinstance(identifier, str) or not identifier:
        raise ServiceError("BAD_PARAMS", "descriptor.id 不能为空")
    target = safe_path(root, f"{PROJECT_REGISTRY_DIR.as_posix()}/{identifier}.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    previous = target.read_bytes() if target.is_file() else None
    if revision is not None:
        current_revision = revision_of(previous) if previous is not None else ""
        if revision != current_revision:
            raise ServiceError("CONFLICT", f"工程组件 {identifier} 已被其他客户端修改")
    atomic_write(target, json_text(descriptor))
    registry, diagnostics = load_registry(project_root=root)
    errors = [item for item in diagnostics if item.level == "error"]
    if errors:
        if previous is not None:
            atomic_write(target, previous.decode("utf-8"))
        else:
            target.unlink(missing_ok=True)
        raise ServiceError("BAD_PARAMS", "；".join(item.message for item in errors))
    result = catalog(path)
    result["saved"] = True
    return result


def delete(path: str, id: str, revision: str | None = None) -> dict:
    root = _root(path)
    if not isinstance(id, str) or not id:
        raise ServiceError("BAD_PARAMS", "id 不能为空")
    target = safe_path(root, f"{PROJECT_REGISTRY_DIR.as_posix()}/{id}.json")
    if not target.is_file():
        raise ServiceError("NOT_FOUND", f"工程组件不存在：{id}")
    previous = target.read_bytes()
    if revision is not None and revision != revision_of(previous):
        raise ServiceError("CONFLICT", f"工程组件 {id} 已被其他客户端修改")
    target.unlink()
    _, diagnostics = load_registry(project_root=root)
    errors = [item for item in diagnostics if item.level == "error"]
    if errors:
        atomic_write(target, previous.decode("utf-8"))
        raise ServiceError("BAD_PARAMS", "；".join(item.message for item in errors))
    result = catalog(path)
    result["deleted"] = True
    return result
