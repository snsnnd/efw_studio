"""组件注册表：component_registry.json 是前后端唯一来源。"""
from __future__ import annotations

import json
from pathlib import Path


_DATA = json.loads((Path(__file__).resolve().parents[1] / "component_registry.json").read_text(encoding="utf-8"))
CATEGORIES: list[tuple[str, list[str]]] = [
    (str(category), [str(item) for item in types])
    for category, types in _DATA["categories"]
]
COMPONENTS: dict[str, dict] = _DATA["components"]


def contract(node_type: str) -> dict | None:
    return COMPONENTS.get(node_type)
