"""项目会话：把项目目录变成一个可供编译器/迁移器消费的只读快照。

CLI、Service、v2 适配层都通过这里加载快照；CLI 不再承担库职责。
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from efw_studio.compiler.api import ProjectSnapshot, sort_diagnostics
from efw_studio.compiler.canonical import digest, sha256_hex
from efw_studio.compiler.registry import load_registry
from efw_studio.platform import resolve_backend_for_resources, resolve_target
from efw_studio.source.c_provider import collect_facts, collect_header_facts
from efw_studio.source.snapshot import build_index, read_source_files
from efw_studio.source.toolchain import (
    build_context,
    collect_record_facts,
    detect_toolchain,
    referenced_record_headers,
)

SOURCE_SUFFIXES = {".c", ".h"}


def runtime_source_hash() -> str:
    """Hash the EFW sources that are compiled into generated Host projects.

    The generated C is only valid together with the Runtime sources it targets;
    keep that dependency in the same fingerprint as the project sources.
    """
    runtime = Path(__file__).resolve().parents[1] / "efw"
    entries: list[dict[str, str]] = []
    for item in sorted(runtime.rglob("*")):
        relative = item.relative_to(runtime).as_posix()
        if not item.is_file() or not (relative.startswith("src/") or relative.startswith("include/") or relative == "CMakeLists.txt"):
            continue
        entries.append({"path": relative, "sha256": sha256_hex(item.read_bytes())})
    return digest(entries)


def source_paths(root: Path, model: dict, registry: object | None = None) -> list[str]:
    """枚举 scan_roots、模块 source_dir 与组件 implementation sources。"""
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
    for component in getattr(registry, "components", ()) or ():
        execution = getattr(component, "execution", None)
        if not isinstance(execution, dict):
            continue
        for relative in (*execution.get("sources", ()), *execution.get("headers", ())):
            if isinstance(relative, str):
                paths.add(relative)
    return sorted(paths)


def load_snapshot(
    project: Path,
    *,
    defines: tuple[tuple[str, str], ...] = (),
    registry_override: object | None = None,
    registry_diagnostics_override: tuple[object, ...] | None = None,
) -> ProjectSnapshot:
    """读取 efw.json、源码与工具链事实，返回不可变编译快照。"""
    model_path = project / "efw.json"
    model = json.loads(model_path.read_text(encoding="utf-8"))
    if not isinstance(model, dict):
        raise ValueError("efw.json 顶层必须是对象")
    registry, registry_diagnostics = (
        (registry_override, registry_diagnostics_override or ())
        if registry_override is not None
        else load_registry(project_root=project)
    )
    files, read_diagnostics = read_source_files(project, source_paths(project, model, registry))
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
    platform = model.get("platform")
    target_resolution = resolve_target(model) if isinstance(platform, dict) and isinstance(platform.get("profile"), str) else None
    resource_backend = resolve_backend_for_resources(model)
    target_resources = resource_backend.resources.load(project, model) if resource_backend is not None else None
    return ProjectSnapshot(
        model=model,
        model_revision="working",
        sources=files,
        source_index=index,
        profile=platform if isinstance(platform, dict) else None,
        target_profile=target_resolution.target if target_resolution is not None and target_resolution.ok else None,
        target_resources=target_resources,
        build_context=context,
        runtime_source_hash=runtime_source_hash(),
        registry=registry,
        registry_diagnostics=registry_diagnostics,
    )


class ProjectSession:
    """轻量会话封装；当前不做缓存，调用方可以按需复用 snapshot。"""

    def __init__(self, root: Path):
        self.root = root

    def snapshot(self, *, defines: tuple[tuple[str, str], ...] = ()) -> ProjectSnapshot:
        return load_snapshot(self.root, defines=defines)
