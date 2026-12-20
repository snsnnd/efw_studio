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
    Diagnostic,
    DiagnosticLocation,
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
from efw_studio.platform import resource_binding_status, resolve_for_model, resolve_target, target_diagnostics


def _profile_hash(
    profile: object | None,
    target_profile: object | None = None,
    target_resources: object | None = None,
) -> str:
    payload: dict[str, object] = {}
    if isinstance(profile, Mapping):
        payload["project"] = profile
    else:
        as_dict = getattr(profile, "as_dict", None)
        if callable(as_dict):
            payload["project"] = as_dict()
    target_as_dict = getattr(target_profile, "as_dict", None)
    if callable(target_as_dict):
        payload["resolved_target"] = target_as_dict()
    resources_as_dict = getattr(target_resources, "as_dict", None)
    if callable(resources_as_dict):
        payload["target_resources"] = resources_as_dict()
    return digest(payload)


def _registry(snapshot: ProjectSnapshot):
    if snapshot.registry is None:
        return load_registry()
    return snapshot.registry, tuple(getattr(snapshot, "registry_diagnostics", ()) or ())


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
        registry_hash=str(getattr(registry, "hash", "")),
        profile_hash=_profile_hash(snapshot.profile, snapshot.target_profile, snapshot.target_resources),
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
    resolution = resolve_target(model)
    target_backend = resolve_for_model(model)
    kind = target_backend.profile.kind if target_backend is not None else str(platform.get("kind") or "host")
    backend = target_backend.backend_id if target_backend is not None else resolution.backend or str(build.get("backend") or "")
    target_id = target_backend.profile.id if target_backend is not None else (resolution.target.id if resolution.target is not None else str(platform.get("profile") or ""))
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
        target_id=target_id,
        capabilities=tuple(sorted(target_backend.profile.capabilities)) if target_backend is not None else (
            tuple(sorted(resolution.target.capabilities)) if resolution.target is not None else ()
        ),
    )

def _resource_binding_diagnostics(snapshot: ProjectSnapshot, graph: object) -> list:
    """Match native component resource requirements against external target facts."""
    target = snapshot.target_profile
    if target is None:
        return []
    capabilities = set(getattr(target, "capabilities", ()) or ())
    manifest = snapshot.target_resources
    diagnostics = []
    for node in getattr(graph, "nodes", ()) or ():
        binding = node.get("resource_binding") if isinstance(node, Mapping) else None
        if not isinstance(binding, Mapping):
            continue
        node_id = str(node.get("id") or "")
        capability = binding.get("capability")
        if isinstance(capability, str) and capability not in capabilities:
            diagnostics.append(
                Diagnostic(
                    code="EFW0340",
                    level="error",
                    phase="resolve",
                    message=f"目标 {target.id} 未提供组件能力：{capability}",
                    hint="选择支持该 HAL capability 的目标，或由 Target Platform Provider 接入它",
                    location=DiagnosticLocation(file="efw.json", node_id=node_id),
                    subject=f"node:{node_id}",
                    reason="target-capability-missing",
                )
            )
            continue
        props = node.get("props") if isinstance(node, Mapping) else {}
        resource_id = props.get("resource") if isinstance(props, Mapping) else None
        if not isinstance(resource_id, str) or not resource_id.strip():
            diagnostics.append(
                Diagnostic(
                    code="EFW0340",
                    level="error",
                    phase="resolve",
                    message=f"组件 {node_id} 必须引用 CubeMX 外部资源",
                    hint="在组件属性中填写 .ioc 的 GPIO_Label 资源名",
                    location=DiagnosticLocation(file="efw.json", node_id=node_id, port="resource"),
                    subject=f"node:{node_id}",
                    reason="resource-binding-required",
                )
            )
            continue
        resource_kind = binding.get("resource_kind")
        if isinstance(resource_kind, str):
            ok, message = resource_binding_status(manifest, resource_id.strip(), resource_kind)
            if not ok:
                diagnostics.append(
                    Diagnostic(
                        code="EFW0340",
                        level="error",
                        phase="resolve",
                        message=f"组件 {node_id} 的外部资源无效：{message}",
                        hint="检查 platform.ioc 和 CubeMX GPIO_Label；Studio 不会修改 .ioc",
                        location=DiagnosticLocation(file="efw.json", node_id=node_id, port="resource"),
                        subject=f"node:{node_id}",
                        reason="resource-binding-invalid",
                    )
                )
    return diagnostics


def check_project(
    snapshot: ProjectSnapshot, options: CompileOptions | None = None
) -> CheckResult:
    chosen = options or CompileOptions()
    diagnostics = list(validate_model(snapshot.model))
    if snapshot.model.get("version") == 2:
        diagnostics.extend(target_diagnostics(snapshot.model))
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
        diagnostics.extend(_resource_binding_diagnostics(snapshot, graph))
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
