"""受约束的 v2 蓝图操作：供 UI/CLI 共用的稳定模型编辑原语。"""
from __future__ import annotations

from copy import deepcopy
from math import ceil
from typing import Any, Mapping

from efw_studio.fsutil import ServiceError


SUPPORTED = {
    "insert_component",
    "remove_component",
    "insert_link",
    "remove_link",
    "set_property",
    "set_label",
    "set_binding",
    "move_node",
}


def apply_operations(
    model: Mapping[str, object],
    layout: Mapping[str, object] | None,
    operations: object,
) -> dict[str, object]:
    """Apply a small, deterministic patch without doing semantic compilation.

    The operation list changes only the blueprint model and its layout. Full schema,
    registry, binding and graph validation remains the compiler's responsibility.
    """
    if not isinstance(model, Mapping) or model.get("version") != 2:
        raise ServiceError("BAD_PARAMS", "model 必须是 version=2 的 JSON 对象")
    if isinstance(operations, Mapping):
        operations = operations.get("operations")
    if not isinstance(operations, list) or not operations:
        raise ServiceError("BAD_PARAMS", "operations 必须是非空 JSON 数组")

    next_model = deepcopy(dict(model))
    components = next_model.get("components")
    links = next_model.get("links")
    if not isinstance(components, list):
        components = []
    if not isinstance(links, list):
        links = []
    next_model["components"] = components
    next_model["links"] = links

    next_layout = _layout_copy(layout)
    changed_model = False
    changed_layout = False
    removed: list[str] = []
    applied: list[dict[str, object]] = []

    for index, raw in enumerate(operations):
        if not isinstance(raw, Mapping):
            raise ServiceError("BAD_PARAMS", f"operations[{index}] 必须是对象")
        kind = raw.get("op")
        if not isinstance(kind, str) or kind not in SUPPORTED:
            raise ServiceError("BAD_PARAMS", f"不支持的蓝图操作：{kind!r}")
        if kind == "insert_component":
            component = _insert_component(next_model, raw)
            next_model["components"].append(component)
            _place_new_node(next_layout, next_model, component["id"])
            changed_model = True
            changed_layout = True
            applied.append({"op": kind, "id": component["id"]})
        elif kind == "remove_component":
            ids = _string_ids(raw, "id", "ids")
            before = len(next_model["components"])
            target = _descendants(next_model["components"], ids)
            next_model["components"] = [item for item in next_model["components"] if item.get("id") not in target]
            for item in next_model["components"]:
                if isinstance(item, Mapping) and isinstance(item.get("init_after"), list):
                    item["init_after"] = [value for value in item["init_after"] if value not in target]
            next_model["links"] = [
                item for item in next_model["links"]
                if not isinstance(item, Mapping)
                or not _link_touches(item, target)
            ]
            next_layout["nodes"] = {key: value for key, value in next_layout["nodes"].items() if key not in target}
            next_layout["views"] = {key: value for key, value in next_layout["views"].items() if key not in target}
            if len(next_model["components"]) == before:
                raise ServiceError("NOT_FOUND", f"组件不存在：{', '.join(sorted(ids))}")
            removed.extend(sorted(target))
            changed_model = True
            changed_layout = True
            applied.append({"op": kind, "removed": sorted(target)})
        elif kind == "insert_link":
            link = _insert_link(raw)
            if any(isinstance(item, Mapping) and item.get("id") == link["id"] for item in next_model["links"]):
                raise ServiceError("CONFLICT", f"连线 ID 已存在：{link['id']}")
            next_model["links"].append(link)
            changed_model = True
            applied.append({"op": kind, "id": link["id"]})
        elif kind == "remove_link":
            link_id = _required_string(raw, "id")
            before = len(next_model["links"])
            next_model["links"] = [item for item in next_model["links"] if not isinstance(item, Mapping) or item.get("id") != link_id]
            if len(next_model["links"]) == before:
                raise ServiceError("NOT_FOUND", f"连线不存在：{link_id}")
            changed_model = True
            applied.append({"op": kind, "id": link_id})
        elif kind == "set_property":
            component = _component(next_model, raw)
            key = _required_string(raw, "key")
            props = component.get("props")
            if not isinstance(props, dict):
                props = {}
                component["props"] = props
            if raw.get("delete") is True:
                props.pop(key, None)
            else:
                props[key] = deepcopy(raw.get("value"))
            changed_model = True
            applied.append({"op": kind, "id": component["id"], "key": key})
        elif kind == "set_label":
            component = _component(next_model, raw)
            if raw.get("label") is None:
                component.pop("label", None)
            elif not isinstance(raw.get("label"), str):
                raise ServiceError("BAD_PARAMS", "set_label.label 必须是字符串或 null")
            else:
                component["label"] = raw["label"]
            changed_model = True
            applied.append({"op": kind, "id": component["id"]})
        elif kind == "set_binding":
            component = _component(next_model, raw)
            name = _required_string(raw, "name")
            binding = raw.get("binding")
            bindings = component.get("bindings")
            if raw.get("clear") is True:
                if isinstance(bindings, dict):
                    bindings.pop(name, None)
                    if not bindings:
                        component.pop("bindings", None)
                changed_model = True
                applied.append({"op": kind, "id": component["id"], "name": name, "cleared": True})
                continue
            if binding is None:
                function = _required_string(raw, "function")
                binding = {"function": function}
                for field in ("args", "returns", "context"):
                    if field in raw:
                        binding[field] = deepcopy(raw[field])
            if not isinstance(binding, Mapping):
                raise ServiceError("BAD_PARAMS", "set_binding.binding 必须是对象")
            bindings = component.get("bindings")
            if not isinstance(bindings, dict):
                bindings = {}
                component["bindings"] = bindings
            bindings[name] = deepcopy(dict(binding))
            changed_model = True
            applied.append({"op": kind, "id": component["id"], "name": name})
        elif kind == "move_node":
            node_id = _required_string(raw, "id", "node")
            x = _number(raw, "x")
            y = _number(raw, "y")
            if not any(isinstance(item, Mapping) and item.get("id") == node_id for item in next_model["components"]):
                raise ServiceError("NOT_FOUND", f"组件不存在：{node_id}")
            next_layout["nodes"][node_id] = {"x": x, "y": y}
            changed_layout = True
            applied.append({"op": kind, "id": node_id})

    return {
        "model": next_model,
        "layout": next_layout,
        "changed_model": changed_model,
        "changed_layout": changed_layout,
        "removed": removed,
        "applied": applied,
    }


def _layout_copy(layout: Mapping[str, object] | None) -> dict[str, object]:
    result = deepcopy(dict(layout)) if isinstance(layout, Mapping) else {}
    result.setdefault("version", 1)
    if not isinstance(result.get("nodes"), dict):
        result["nodes"] = {}
    if not isinstance(result.get("views"), dict):
        result["views"] = {}
    return result


def _required_string(value: Mapping[str, object], *names: str) -> str:
    for name in names:
        candidate = value.get(name)
        if isinstance(candidate, str) and candidate:
            return candidate
    raise ServiceError("BAD_PARAMS", f"缺少字符串参数：{' 或 '.join(names)}")


def _number(value: Mapping[str, object], name: str) -> int | float:
    candidate = value.get(name)
    if isinstance(candidate, bool) or not isinstance(candidate, (int, float)):
        raise ServiceError("BAD_PARAMS", f"{name} 必须是数字")
    return candidate


def _string_ids(value: Mapping[str, object], one: str, many: str) -> set[str]:
    if isinstance(value.get(many), list):
        ids = {item for item in value[many] if isinstance(item, str) and item}
    else:
        candidate = value.get(one)
        ids = {candidate} if isinstance(candidate, str) and candidate else set()
    if not ids:
        raise ServiceError("BAD_PARAMS", f"需要 {one} 或 {many}")
    return ids


def _component(model: Mapping[str, object], operation: Mapping[str, object]) -> dict[str, object]:
    node_id = _required_string(operation, "id", "node")
    for item in model["components"]:
        if isinstance(item, dict) and item.get("id") == node_id:
            return item
    raise ServiceError("NOT_FOUND", f"组件不存在：{node_id}")


def _insert_component(model: Mapping[str, object], operation: Mapping[str, object]) -> dict[str, object]:
    node_id = _required_string(operation, "id")
    node_type = _required_string(operation, "type")
    if any(isinstance(item, Mapping) and item.get("id") == node_id for item in model["components"]):
        raise ServiceError("CONFLICT", f"组件 ID 已存在：{node_id}")
    component = operation.get("component")
    if component is not None:
        if not isinstance(component, Mapping):
            raise ServiceError("BAD_PARAMS", "insert_component.component 必须是对象")
        result = deepcopy(dict(component))
        result.setdefault("id", node_id)
        result.setdefault("type", node_type)
    else:
        result = {"id": node_id, "type": node_type}
        if isinstance(operation.get("parent"), str) and operation["parent"]:
            result["parent"] = operation["parent"]
        if isinstance(operation.get("props"), Mapping):
            result["props"] = deepcopy(dict(operation["props"]))
        if isinstance(operation.get("bindings"), Mapping):
            result["bindings"] = deepcopy(dict(operation["bindings"]))
        if isinstance(operation.get("label"), str):
            result["label"] = operation["label"]
        if node_type == "module":
            result.setdefault("source_dir", f"src/{node_id}")
        _defaults(result, model)
    if result.get("id") != node_id or result.get("type") != node_type:
        raise ServiceError("BAD_PARAMS", "insert_component 的 component.id/type 必须与操作参数一致")
    return result


def _defaults(component: dict[str, object], model: Mapping[str, object]) -> None:
    node_type = component.get("type")
    needs_props = node_type in {
        "task.tick", "event.topic", "event.publisher", "event.subscriber",
        "state.state", "state.branch",
    }
    existing = component.get("props")
    if existing is None and not needs_props:
        return
    props = existing if isinstance(existing, dict) else {}
    component["props"] = props
    tick_ms = model.get("tick_ms", 1)
    tick_ms = tick_ms if isinstance(tick_ms, int) and not isinstance(tick_ms, bool) and tick_ms > 0 else 1
    if node_type == "task.tick":
        period = max(1, ceil(10 / tick_ms) * tick_ms)
        props.setdefault("period_ms", period)
        props.setdefault("deadline_ms", period)
    elif node_type == "event.topic":
        names = {
            item.get("props", {}).get("name")
            for item in model.get("components", [])
            if isinstance(item, Mapping) and item.get("type") == "event.topic" and isinstance(item.get("props"), Mapping)
        }
        base = str(component["id"])
        topic_name = base
        index = 2
        while topic_name in names:
            topic_name = f"{base}_{index}"
            index += 1
        props.setdefault("name", topic_name)
        props.setdefault("mode", "latest")
        props.setdefault("payload_type", "void")
    elif node_type in ("event.publisher", "event.subscriber"):
        topic = next((item.get("id") for item in model.get("components", []) if isinstance(item, Mapping) and item.get("type") == "event.topic"), "")
        props.setdefault("topic_ref", topic)
    elif node_type == "state.state":
        props.setdefault("machine", "main")
        parent = component.get("parent")
        props.setdefault("initial", not any(
            isinstance(item, Mapping)
            and item.get("type") == "state.state"
            and item.get("parent") == parent
            and isinstance(item.get("props"), Mapping)
            and item.get("props", {}).get("machine") == "main"
            and item.get("props", {}).get("initial") is True
            for item in model.get("components", [])
        ))
    elif node_type == "state.branch":
        props.setdefault("machine", "main")
        props.setdefault("true_event", "")
        props.setdefault("false_event", "")


def _insert_link(operation: Mapping[str, object]) -> dict[str, object]:
    raw = operation.get("link")
    if raw is not None:
        if not isinstance(raw, Mapping):
            raise ServiceError("BAD_PARAMS", "insert_link.link 必须是对象")
        link = deepcopy(dict(raw))
    else:
        link = {
            "id": operation.get("id"),
            "kind": operation.get("kind", "connection"),
            "channel": operation.get("channel", "event"),
            "from": {"node": operation.get("from_node"), "port": operation.get("from_port")},
            "to": {"node": operation.get("to_node"), "port": operation.get("to_port")},
        }
    link_id = link.get("id")
    if not isinstance(link_id, str) or not link_id:
        raise ServiceError("BAD_PARAMS", "insert_link.id 不能为空")
    if link.get("channel") not in ("event", "data"):
        raise ServiceError("BAD_PARAMS", "insert_link.channel 只能是 event 或 data")
    for side in ("from", "to"):
        endpoint = link.get(side)
        if not isinstance(endpoint, Mapping) or not isinstance(endpoint.get("node"), str) or not isinstance(endpoint.get("port"), str):
            raise ServiceError("BAD_PARAMS", f"insert_link.{side} 必须包含 node 和 port")
    return link


def _descendants(components: list[object], ids: set[str]) -> set[str]:
    result = set(ids)
    changed = True
    while changed:
        changed = False
        for item in components:
            if isinstance(item, Mapping) and item.get("parent") in result and item.get("id") not in result:
                result.add(str(item["id"]))
                changed = True
    return result


def _link_touches(link: Mapping[str, object], ids: set[str]) -> bool:
    return any(
        isinstance(link.get(side), Mapping) and link[side].get("node") in ids
        for side in ("from", "to")
    )


def _place_new_node(layout: dict[str, object], model: Mapping[str, object], node_id: str) -> None:
    if node_id in layout["nodes"]:
        return
    index = len(layout["nodes"])
    layout["nodes"][node_id] = {"x": 80 + (index % 8) * 220, "y": 80 + (index // 8) * 140}
