"""编译流水线：schema → resolve → schedule → codegen（§17.4）。

外部只依赖 ProjectSnapshot；不读写工程文件、不扫描源码、不维护第二套状态。
有 error 时 plan 为空、artifacts 为空，调用方不得落盘。
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict

from efw_studio.compiler.api import (
    BuildInputs,
    CheckResult,
    CompileOptions,
    CompileResult,
    ProjectSnapshot,
    has_error,
    sort_diagnostics,
)
from efw_studio.compiler.canonical import (
    digest,
    input_fingerprint,
    request_hash,
    semantic_hash,
    sources_hash,
)
from efw_studio.compiler.codegen import generate_artifacts
from efw_studio.compiler.registry import load_registry
from efw_studio.compiler.resolve import resolve_model
from efw_studio.compiler.schedule import build_plan
from efw_studio.compiler.schema import validate_execution_plan, validate_model, validate_resolved_graph


def _profile_hash(profile: object | None) -> str:
    if isinstance(profile, Mapping):
        return digest(profile)
    as_dict = getattr(profile, "as_dict", None)
    if callable(as_dict):
        return digest(as_dict())
    return digest({})


def _registry(snapshot: ProjectSnapshot):
    if snapshot.registry is None:
        return load_registry()
    return snapshot.registry, ()


def _fingerprint(
    snapshot: ProjectSnapshot,
    semantic: str,
    registry,
    options: CompileOptions,
    build_inputs: BuildInputs | None,
) -> str:
    index = snapshot.source_index
    return input_fingerprint(
        semantic,
        sources_sha256=sources_hash(snapshot.sources),
        registry_hash=str(getattr(registry, "registry_hash", "")),
        profile_hash=_profile_hash(snapshot.profile),
        runtime_source_hash=snapshot.runtime_source_hash,
        effective_build_hash=str(getattr(index, "effective_build_hash", "")),
        build_hash=digest(asdict(build_inputs)) if build_inputs is not None else "",
        options=options,
    )


def build_inputs_for(snapshot: ProjectSnapshot) -> BuildInputs | None:
    """从模型/源码派生构建入口所需的项目信息；不写绝对路径。"""
    if snapshot.build_inputs is not None:
        return snapshot.build_inputs
    model = snapshot.model
    if model.get("version") != 2:
        return None
    platform = model.get("platform") if isinstance(model.get("platform"), Mapping) else {}
    build = model.get("build") if isinstance(model.get("build"), Mapping) else {}
    kind = str(platform.get("kind") or "host")
    backend = str(build.get("backend") or ("keil" if kind == "stm32" else "host_cmake"))
    include_roots: list[str] = []
    for source in (platform.get("include_roots"), build.get("extra_include_roots")):
        if isinstance(source, list):
            include_roots.extend(str(item) for item in source if isinstance(item, str))
    defines: list[tuple[str, str]] = []
    raw_defines = build.get("defines")
    if isinstance(raw_defines, Mapping):
        defines = [(str(key), str(value)) for key, value in raw_defines.items()]
    user_sources = tuple(
        sorted(
            source.path
            for source in snapshot.sources
            if source.path.endswith(".c") and not source.path.startswith("generated/")
        )
    )
    index = snapshot.source_index
    has_main = any(
        getattr(fact, "name", "") == "main" and getattr(fact, "definition", False)
        for fact in (getattr(index, "functions", ()) or ())
    )
    if not has_main:
        has_main = any(re.search(r"\b(?:int|void)\s+main\s*\(", source.content) for source in snapshot.sources)
    tick = model.get("tick_ms", 1)
    return BuildInputs(
        project_name=str(model.get("name") or "efw_app"),
        platform_kind=kind,
        backend=backend,
        configuration=str(build.get("configuration") or "Release"),
        tick_ms=tick if isinstance(tick, int) and not isinstance(tick, bool) and tick > 0 else 1,
        user_sources=user_sources,
        include_roots=tuple(include_roots),
        defines=tuple(defines),
        has_user_main=has_main,
    )


def check_project(
    snapshot: ProjectSnapshot, options: CompileOptions | None = None
) -> CheckResult:
    chosen = options or CompileOptions()
    diagnostics = list(validate_model(snapshot.model))
    request = request_hash(snapshot.model)
    if has_error(tuple(diagnostics)):
        return CheckResult(
            ok=False,
            diagnostics=tuple(sort_diagnostics(diagnostics)),
            request_hash=request,
        )

    registry, registry_diagnostics = _registry(snapshot)
    diagnostics.extend(registry_diagnostics)
    source_index = getattr(snapshot, "source_index", None)
    if source_index is not None:
        diagnostics.extend(getattr(source_index, "diagnostics", ()) or ())
    semantic = semantic_hash(snapshot.model)
    resolved = resolve_model(snapshot.model, registry, chosen, snapshot.source_index)
    diagnostics.extend(resolved.diagnostics)
    graph = resolved.graph
    if graph is not None:
        diagnostics.extend(validate_resolved_graph(graph.as_dict()))

    fingerprint = _fingerprint(snapshot, semantic, registry, chosen, build_inputs_for(snapshot))
    plan = None
    if not has_error(tuple(diagnostics)):
        plan, plan_diagnostics = build_plan(graph, fingerprint)
        diagnostics.extend(plan_diagnostics)
        if plan is not None:
            diagnostics.extend(validate_execution_plan(plan))

    ok = not has_error(tuple(diagnostics))
    return CheckResult(
        ok=ok,
        diagnostics=tuple(sort_diagnostics(diagnostics)),
        graph=graph,
        plan=plan if ok else None,
        semantic_hash=semantic,
        input_fingerprint=fingerprint,
        request_hash=request,
    )


def compile_project(
    snapshot: ProjectSnapshot, options: CompileOptions | None = None
) -> CompileResult:
    checked = check_project(snapshot, options)
    if not checked.ok or checked.plan is None:
        return CompileResult(
            ok=False,
            diagnostics=checked.diagnostics,
            input_fingerprint=checked.input_fingerprint,
        )

    artifacts, diagnostics = generate_artifacts(
        checked.graph,
        checked.plan,
        checked.input_fingerprint or "",
        build_inputs=build_inputs_for(snapshot),
    )
    if has_error(diagnostics) or not artifacts:
        return CompileResult(
            ok=False,
            diagnostics=tuple(sort_diagnostics(list(checked.diagnostics) + list(diagnostics))),
            plan=checked.plan,
            input_fingerprint=checked.input_fingerprint,
        )
    return CompileResult(
        ok=True,
        diagnostics=tuple(sort_diagnostics(list(checked.diagnostics) + list(diagnostics))),
        plan=checked.plan,
        artifacts=artifacts,
        input_fingerprint=checked.input_fingerprint,
    )
