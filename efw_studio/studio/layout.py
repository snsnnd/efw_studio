"""layout.json 读取与校验：布局不参与检查/生成，损坏只降级为警告。"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from efw_studio.fsutil import revision_of

LAYOUT_FILE = "layout.json"
_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class LayoutError(ValueError):
    """请求保存的布局不是合法闭合结构。"""


@dataclass(frozen=True)
class LayoutRead:
    data: dict
    revision: str
    error: dict | None
    warnings: tuple[dict, ...]


def empty_layout() -> dict:
    return {"version": 1, "nodes": {}, "views": {}}


def read_layout(root: Path, model: Mapping[str, object]) -> LayoutRead:
    path = root / LAYOUT_FILE
    if not path.is_file():
        return LayoutRead(empty_layout(), "", None, ())
    try:
        raw = path.read_bytes()
    except OSError as error:
        return LayoutRead(empty_layout(), "", {"code": "LAYOUT_IO", "message": str(error)}, ())
    revision = revision_of(raw)
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        return LayoutRead(
            empty_layout(),
            revision,
            {"code": "LAYOUT_INVALID", "message": f"layout.json 不是合法 JSON：{error}"},
            (),
        )
    if not isinstance(value, dict) or value.get("version") != 1:
        return LayoutRead(
            empty_layout(),
            revision,
            {"code": "LAYOUT_INVALID", "message": "layout.json 顶层必须是 version=1 的对象"},
            (),
        )
    warnings: list[dict] = []
    nodes, node_warnings = _read_nodes(value.get("nodes"), model)
    views, view_warnings = _read_views(value.get("views"), model)
    warnings.extend(node_warnings)
    warnings.extend(view_warnings)
    return LayoutRead(
        {"version": 1, "nodes": nodes, "views": views},
        revision,
        None,
        tuple(warnings),
    )


def validate_for_save(value: object, model: Mapping[str, object]) -> dict:
    """保存请求的布局必须是闭合结构，且只引用本次模型中的 ID。"""
    if not isinstance(value, Mapping) or value.get("version") != 1:
        raise LayoutError("layout 顶层必须是 version=1 的对象")
    nodes, warnings = _read_nodes(value.get("nodes"), model)
    views, view_warnings = _read_views(value.get("views"), model)
    errors = [*warnings, *view_warnings]
    if errors:
        first = errors[0]
        raise LayoutError(first["message"])
    return {"version": 1, "nodes": nodes, "views": views}


def _read_nodes(raw: object, model: Mapping[str, object]) -> tuple[dict, list[dict]]:
    if not isinstance(raw, Mapping):
        return {}, [{"code": "LAYOUT_NODES_INVALID", "message": "layout.nodes 必须是对象"}]
    known = _component_ids(model)
    result: dict[str, dict] = {}
    warnings: list[dict] = []
    for name in sorted(raw):
        value = raw[name]
        if not isinstance(name, str) or not _ID.fullmatch(name):
            warnings.append({"code": "LAYOUT_NODE_INVALID", "message": f"布局节点 ID 非法：{name!r}"})
            continue
        if name not in known:
            warnings.append(
                {"code": "LAYOUT_NODE_UNKNOWN", "message": f"布局节点 {name} 不在当前模型中", "node_id": name}
            )
            continue
        parsed = _node(value)
        if parsed is None:
            warnings.append(
                {"code": "LAYOUT_NODE_INVALID", "message": f"布局节点 {name} 的坐标或字段非法", "node_id": name}
            )
            continue
        result[name] = parsed
    return result, warnings


def _read_views(raw: object, model: Mapping[str, object]) -> tuple[dict, list[dict]]:
    if not isinstance(raw, Mapping):
        return {}, [{"code": "LAYOUT_VIEWS_INVALID", "message": "layout.views 必须是对象"}]
    known = _module_ids(model)
    result: dict[str, dict] = {}
    warnings: list[dict] = []
    for name in sorted(raw):
        value = raw[name]
        if not isinstance(name, str) or not _ID.fullmatch(name):
            warnings.append({"code": "LAYOUT_VIEW_INVALID", "message": f"视图 ID 非法：{name!r}"})
            continue
        if name not in known:
            warnings.append(
                {"code": "LAYOUT_VIEW_UNKNOWN", "message": f"视图 {name} 不对应任何模块", "node_id": name}
            )
            continue
        parsed = _view(value)
        if parsed is None:
            warnings.append(
                {"code": "LAYOUT_VIEW_INVALID", "message": f"视图 {name} 的平移或缩放非法", "node_id": name}
            )
            continue
        result[name] = parsed
    return result, warnings


def _node(value: object) -> dict | None:
    if not isinstance(value, Mapping) or set(value) - {"x", "y", "collapsed"}:
        return None
    x, y = value.get("x"), value.get("y")
    if not _finite(x) or not _finite(y):
        return None
    collapsed = value.get("collapsed")
    if collapsed is not None and not isinstance(collapsed, bool):
        return None
    result = {"x": float(x), "y": float(y)}
    if collapsed is not None:
        result["collapsed"] = collapsed
    return result


def _view(value: object) -> dict | None:
    if not isinstance(value, Mapping) or set(value) - {"tx", "ty", "scale"}:
        return None
    tx, ty, scale = value.get("tx"), value.get("ty"), value.get("scale")
    if not _finite(tx) or not _finite(ty) or not _finite(scale):
        return None
    if not 0.1 <= float(scale) <= 4:
        return None
    return {"tx": float(tx), "ty": float(ty), "scale": float(scale)}


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _component_ids(model: Mapping[str, object]) -> set[str]:
    components = model.get("components")
    return {
        str(item["id"])
        for item in components or ()
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }


def _module_ids(model: Mapping[str, object]) -> set[str]:
    components = model.get("components")
    return {
        str(item["id"])
        for item in components or ()
        if isinstance(item, Mapping) and item.get("type") == "module" and isinstance(item.get("id"), str)
    }
