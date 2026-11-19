"""项目会话：把项目目录变成一个可供编译器/迁移器消费的只读快照。

CLI、Service、v2 适配层都通过这里加载快照；CLI 不再承担库职责。
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from efw_studio.compiler.api import ProjectSnapshot, sort_diagnostics
from efw_studio.compiler.canonical import digest
from efw_studio.compiler.registry import load_registry
from efw_studio.source.c_provider import collect_facts, collect_header_facts
from efw_studio.source.snapshot import build_index, read_source_files
from efw_studio.source.toolchain import (
    build_context,
    collect_record_facts,
    detect_toolchain,
    referenced_record_headers,
)

SOURCE_SUFFIXES = {".c", ".h"}


def source_paths(root: Path, model: dict) -> list[str]:
    """枚举模型声明的 scan_roots 与模块 source_dir 下的 C/H 文件。"""
    platform = model.get("platform")
    platform = platform if isinstance(platform, dict) else {}
    paths: set[str] = set()
    configured = platform.get("scan_roots")
    if isinstance(configured, list) and configured:
        roots = [item for item in configured if isinstance(item, str)]
    else:
        # 普通 v2 工程没有 platform.scan_roots 时，构建/索引默认覆盖 src 与 board。
        roots = ["src", "board"]
    for component in model.get("components") or ():
        if not isinstance(component, dict) or component.get("type") != "module":
            continue
        source_dir = component.get("source_dir")
        if isinstance(source_dir, str):
            roots.append(source_dir)
    for relative in dict.fromkeys(roots):
        directory = root / relative
        if not directory.is_dir():
            continue
        for item in sorted(directory.rglob("*")):
            if item.is_file() and item.suffix in SOURCE_SUFFIXES:
                paths.add(item.relative_to(root).as_posix())
    return sorted(paths)


def load_snapshot(
    project: Path,
    *,
    defines: tuple[tuple[str, str], ...] = (),
) -> ProjectSnapshot:
    """读取 efw.json、源码与工具链事实，返回不可变编译快照。"""
    model_path = project / "efw.json"
    model = json.loads(model_path.read_text(encoding="utf-8"))
    if not isinstance(model, dict):
        raise ValueError("efw.json 顶层必须是对象")
    files, read_diagnostics = read_source_files(project, source_paths(project, model))
    context = build_context(model, project, defines)
    toolchain = detect_toolchain()
    facts, index_warnings = collect_facts(files, context, project, toolchain)
    headers = referenced_record_headers(model, files)
    header_facts, header_warnings = collect_header_facts(
        headers,
        context,
        project,
        toolchain,
        known_paths={item.path for item in files},
    )
    facts = (*facts, *header_facts)
    build_hash = digest(
        [
            *[{"path": item.path, "sha256": item.sha256} for item in files],
            {"build": context.as_dict()},
            {"toolchain": toolchain.compiler_id if toolchain is not None else ""},
        ]
    )
    records = collect_record_facts(project, headers, context, toolchain)
    index = build_index(files, facts, build_hash, records)
    warnings = (*read_diagnostics, *index_warnings, *header_warnings)
    if warnings:
        index = replace(index, diagnostics=tuple(sort_diagnostics([*index.diagnostics, *warnings])))
    registry, _ = load_registry()
    platform = model.get("platform")
    return ProjectSnapshot(
        model=model,
        model_revision="working",
        sources=files,
        source_index=index,
        profile=platform if isinstance(platform, dict) else None,
        registry=registry,
    )


class ProjectSession:
    """轻量会话封装；当前不做缓存，调用方可以按需复用 snapshot。"""

    def __init__(self, root: Path):
        self.root = root

    def snapshot(self, *, defines: tuple[tuple[str, str], ...] = ()) -> ProjectSnapshot:
        return load_snapshot(self.root, defines=defines)
