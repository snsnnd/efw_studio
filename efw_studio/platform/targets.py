"""稳定的目标/profile/backend 注册表。

TargetProfile 描述工程目标的语义能力；本机安装了什么工具由 build/doctor
Provider 另行发现。这样同一个 efw.json 不会绑定到某台机器的绝对路径。
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping

from efw_studio.compiler.api import Diagnostic, DiagnosticLocation, EFW0340


@dataclass(frozen=True)
class TargetProfile:
    id: str
    kind: str
    default_backend: str
    backends: frozenset[str]
    capabilities: frozenset[str] = frozenset()
    operations: frozenset[str] = frozenset()
    runtime_platform: str = ""
    toolchain_provider: str = ""
    build_provider: str = ""
    flash_provider: str = ""
    debug_provider: str = ""

    def supports_backend(self, backend: str) -> bool:
        return backend in self.backends

    def supports(self, operation: str) -> bool:
        return operation in self.operations

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "default_backend": self.default_backend,
            "backends": sorted(self.backends),
            "capabilities": sorted(self.capabilities),
            "operations": sorted(self.operations),
            "runtime_platform": self.runtime_platform,
            "toolchain_provider": self.toolchain_provider,
            "build_provider": self.build_provider,
            "flash_provider": self.flash_provider or None,
            "debug_provider": self.debug_provider or None,
        }


@dataclass(frozen=True)
class TargetResolution:
    target: TargetProfile | None
    backend: str
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.target is not None and not self.reason


HOST_TARGET = TargetProfile(
    id="host_default",
    kind="host",
    default_backend="host_cmake",
    backends=frozenset({"host_cmake"}),
    capabilities=frozenset({"efw.platform.host"}),
    operations=frozenset({"check", "generate", "doctor", "build", "run", "export"}),
    runtime_platform="host",
    toolchain_provider="host_native",
    build_provider="host_cmake",
    flash_provider="unsupported",
    debug_provider="deferred",
)

STM32_TARGET = TargetProfile(
    id="stm32_default",
    kind="stm32",
    default_backend="keil",
    backends=frozenset({"keil"}),
    # GPIO/native capabilities are intentionally not advertised yet: the
    # native Provider and target manifest are not wired to codegen.
    capabilities=frozenset({"efw.platform.stm32"}),
    operations=frozenset({"check", "generate", "doctor", "export"}),
    runtime_platform="stm32",
    toolchain_provider="keil_ac6",
    build_provider="keil_external",
    flash_provider="deferred",
    debug_provider="deferred",
)

G431_TARGET = TargetProfile(
    id="stm32g431rbtx",
    kind="stm32",
    default_backend="g431_gnu_make",
    backends=frozenset({"g431_gnu_make"}),
    capabilities=frozenset({"efw.platform.stm32", "efw.target.stm32g4", "efw.board.ct117e"}),
    operations=frozenset({"check", "generate", "doctor", "build", "export", "flash", "debug"}),
    runtime_platform="stm32",
    toolchain_provider="arm_gnu",
    build_provider="g431_gnu_make",
    flash_provider="pyocd",
    debug_provider="arm_gdb",
)

TARGETS: tuple[TargetProfile, ...] = (HOST_TARGET, STM32_TARGET, G431_TARGET)
_TARGET_BY_KEY = {(target.kind, target.id): target for target in TARGETS}


def resolve_target(model: Mapping[str, object]) -> TargetResolution:
    platform = model.get("platform")
    if not isinstance(platform, Mapping):
        return TargetResolution(None, "", "缺少 platform 目标声明")
    kind = platform.get("kind")
    profile_id = platform.get("profile")
    if not isinstance(kind, str) or not isinstance(profile_id, str):
        return TargetResolution(None, "", "platform.kind/profile 必须是字符串")
    build = model.get("build")
    build = build if isinstance(build, Mapping) else {}
    requested = build.get("backend")
    requested_backend = requested if isinstance(requested, str) else ""

    # The registry is the source of provider composition.  Keep the static
    # profile index as a compatibility fallback for diagnostics and callers
    # that still import HOST_TARGET/STM32_TARGET directly.
    from .backend import backend_registry

    registered = [
        item for item in backend_registry().list()
        if item.profile.kind == kind and item.profile.id == profile_id
    ]
    target = registered[0].profile if registered else _TARGET_BY_KEY.get((kind, profile_id))
    if target is None:
        return TargetResolution(None, requested_backend, f"未知目标 profile：{kind}/{profile_id}")

    backend = requested if isinstance(requested, str) and requested else target.default_backend
    if not isinstance(backend, str) or not backend:
        return TargetResolution(target, "", "build.backend 必须是非空字符串")
    if not target.supports_backend(backend):
        return TargetResolution(
            target,
            backend,
            f"目标 {target.id} 不支持 build.backend={backend}；可用值：{', '.join(sorted(target.backends))}",
        )
    if not any(item.backend_id == backend for item in registered):
        return TargetResolution(target, backend, f"目标 Backend 未注册：{kind}/{target.id}/{backend}")
    return TargetResolution(target, backend)


def target_diagnostics(model: Mapping[str, object]) -> tuple[Diagnostic, ...]:
    resolution = resolve_target(model)
    if resolution.ok:
        return ()
    platform = model.get("platform")
    platform = platform if isinstance(platform, Mapping) else {}
    kind = platform.get("kind", "")
    profile = platform.get("profile", "")
    subject = f"target:{kind}/{profile}"
    return (
        Diagnostic(
            code=EFW0340,
            level="error",
            phase="build",
            message=resolution.reason or "目标平台不可用",
            hint="选择已注册的目标 profile/backend 组合",
            location=DiagnosticLocation(file="efw.json", json_pointer="/platform"),
            subject=subject,
            reason="target-unsupported",
        ),
    )
