"""编译流水线：schema → resolve → schedule → codegen（§17.4）。

外部只依赖 ProjectSnapshot；不读写工程文件、不扫描源码、不维护第二套状态。
有 error 时 plan 为空、artifacts 为空，调用方不得落盘。
"""
from __future__ import annotations

from collections.abc import Mapping

from efw_studio.compiler.api import (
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


def _fingerprint(snapshot: ProjectSnapshot, semantic: str, registry, options: CompileOptions) -> str:
    index = snapshot.source_index
    return input_fingerprint(
        semantic,
        sources_sha256=sources_hash(snapshot.sources),
        registry_hash=str(getattr(registry, "registry_hash", "")),
        profile_hash=_profile_hash(snapshot.profile),
        runtime_source_hash=snapshot.runtime_source_hash,
        effective_build_hash=str(getattr(index, "effective_build_hash", "")),
        options=options,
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

    fingerprint = _fingerprint(snapshot, semantic, registry, chosen)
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
        return CompileResult(ok=False, diagnostics=checked.diagnostics)

    artifacts, diagnostics = generate_artifacts(
        checked.graph, checked.plan, checked.input_fingerprint or ""
    )
    if has_error(diagnostics) or not artifacts:
        return CompileResult(
            ok=False,
            diagnostics=tuple(sort_diagnostics(list(checked.diagnostics) + list(diagnostics))),
            plan=checked.plan,
        )
    return CompileResult(
        ok=True,
        diagnostics=tuple(sort_diagnostics(list(checked.diagnostics) + list(diagnostics))),
        plan=checked.plan,
        artifacts=artifacts,
    )
