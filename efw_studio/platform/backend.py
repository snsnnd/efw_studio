"""Resolved target backends for the target-platform system.

A backend is the single, project-facing bundle of platform capabilities.  The
registry owns selection; callers should not select individual providers by
looking at target kind or provider IDs.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from threading import RLock

from .capabilities import OperationStatus, TargetCapabilities, legacy_capability
from .providers import (
    BuildProvider,
    DebugProvider,
    FlashProvider,
    ResourceProvider,
    ToolchainProvider,
    build_provider,
    debug_provider,
    flash_provider,
    toolchain_provider,
)
from .hardware import GdbDebugProvider, PyOcdFlashProvider
from .g431 import G431GnuToolchainProvider, G431MakeBuildProvider
from .resources import NullResourceProvider, CubeMxResourceProvider
from .targets import G431_TARGET, HOST_TARGET, STM32_TARGET, TargetProfile


@dataclass(frozen=True)
class TargetBackend:
    """One resolved target/profile/backend and all of its platform services."""

    profile: TargetProfile
    backend_id: str
    toolchain: ToolchainProvider | None
    build: BuildProvider | None
    resources: ResourceProvider
    flash: FlashProvider | None
    debug: DebugProvider | None

    @property
    def id(self) -> str:
        return f"{self.profile.id}:{self.backend_id}"

    @property
    def kind(self) -> str:
        return self.profile.kind

    def supports(self, operation: str) -> bool:
        if operation == "build":
            return self.build is not None and self.build.supports(operation)
        if operation == "flash":
            return self.flash is not None and getattr(self.flash, "status", "implemented") == "implemented"
        if operation == "debug":
            return self.debug is not None and getattr(self.debug, "status", "implemented") == "implemented"
        return self.profile.supports(operation)

    def capability_report(self) -> TargetCapabilities:
        """Return the structured capability view for this resolved backend."""
        capabilities = tuple(
            legacy_capability(item, provider=self.id)
            for item in sorted(self.profile.capabilities)
        )
        operations: list[OperationStatus] = []
        for operation in ("check", "generate", "doctor", "build", "run", "export", "flash", "debug"):
            if operation in {"build", "run"} and self.build is not None:
                provider = self.build
                supported = provider.supports(operation)
                status = "ready" if supported and getattr(provider, "status", "implemented") == "implemented" else getattr(provider, "status", "unsupported")
                operations.append(OperationStatus(operation, supported, status, getattr(provider, "id", ""), getattr(provider, "message", "") if not supported else ""))
                continue
            if operation in {"flash", "debug"}:
                provider = self.flash if operation == "flash" else self.debug
                status = getattr(provider, "status", "unsupported") if provider is not None else "unsupported"
                operations.append(OperationStatus(operation, status == "implemented", status, getattr(provider, "id", "") if provider else "", getattr(provider, "message", "") if provider else ""))
                continue
            supported = self.profile.supports(operation)
            operations.append(OperationStatus(operation, supported, "available" if supported else "unsupported", self.id))
        return TargetCapabilities(self.profile.id, self.backend_id, capabilities, tuple(operations))

    def provider_metadata(self) -> dict[str, object]:
        build = self.build
        return {
            "toolchain": {
                "id": getattr(self.toolchain, "id", self.profile.toolchain_provider),
                "status": getattr(self.toolchain, "status", "unsupported"),
            },
            "build": {
                "id": getattr(build, "id", self.profile.build_provider),
                "status": getattr(build, "status", "unsupported"),
                "operations": sorted(getattr(build, "operations", ())),
            },
            "flash": {
                "id": getattr(self.flash, "id", self.profile.flash_provider or None),
                "status": getattr(self.flash, "status", "unsupported"),
            },
            "debug": {
                "id": getattr(self.debug, "id", self.profile.debug_provider or None),
                "status": getattr(self.debug, "status", "unsupported"),
            },
            "resources": {"id": getattr(self.resources, "id", "unknown")},
        }


class BackendRegistry:
    """Deterministic registry for complete backend bundles."""

    def __init__(self, backends: Iterable[TargetBackend] = ()) -> None:
        self._lock = RLock()
        self._backends: dict[tuple[str, str, str], TargetBackend] = {}
        for backend in backends:
            self.register(backend)

    def register(self, backend: TargetBackend, *, replace: bool = False) -> TargetBackend:
        key = (backend.profile.kind, backend.profile.id, backend.backend_id)
        with self._lock:
            if key in self._backends and not replace:
                raise ValueError(f"目标 Backend 已注册：{key[0]}/{key[1]}/{key[2]}")
            self._backends[key] = backend
        return backend

    def list(self) -> tuple[TargetBackend, ...]:
        with self._lock:
            return tuple(sorted(self._backends.values(), key=lambda item: item.id))

    def profiles(self) -> tuple[TargetBackend, ...]:
        """Return one backend per profile for discovery, in stable order."""
        selected: dict[str, TargetBackend] = {}
        for backend in self.list():
            selected.setdefault(backend.profile.id, backend)
        return tuple(sorted(selected.values(), key=lambda item: item.profile.id))

    def resolve(self, model: Mapping[str, object]) -> TargetBackend | None:
        platform = model.get("platform")
        if not isinstance(platform, Mapping):
            return None
        kind = platform.get("kind")
        profile_id = platform.get("profile")
        if not isinstance(kind, str) or not isinstance(profile_id, str):
            return None
        build = model.get("build")
        build = build if isinstance(build, Mapping) else {}
        requested = build.get("backend")
        candidates = [item for item in self.list() if item.profile.kind == kind and item.profile.id == profile_id]
        if not candidates:
            return None
        backend_id = requested if isinstance(requested, str) and requested else candidates[0].profile.default_backend
        return next((item for item in candidates if item.backend_id == backend_id), None)

    def resolve_for_model(self, model: Mapping[str, object]) -> TargetBackend | None:
        """Resolve a backend for current and legacy models.

        Legacy/imported models may omit ``platform.profile``; the registry then
        selects the default backend for the declared kind instead of a generic
        service hardcoding a platform default.
        """
        backend = self.resolve(model)
        if backend is not None:
            return backend
        platform = model.get("platform")
        if not isinstance(platform, Mapping) or not isinstance(platform.get("kind"), str):
            return None
        build = model.get("build")
        build = build if isinstance(build, Mapping) else {}
        requested = build.get("backend")
        if isinstance(requested, str) and requested:
            found = self.for_kind_backend(str(platform["kind"]), requested)
            if found is not None:
                return found
        return self.for_kind(str(platform["kind"]))

    def for_kind(self, kind: str) -> TargetBackend | None:
        """Return the default registered backend for a platform kind.

        Used for legacy models that predate ``platform.profile``; the registry
        still owns the choice, so callers never branch on provider IDs.
        """
        with self._lock:
            matches = [item for item in self._backends.values() if item.profile.kind == kind]
        return sorted(matches, key=lambda item: (item.profile.default_backend != item.backend_id, item.id))[0] if matches else None

    def for_kind_backend(self, kind: str, backend_id: str) -> TargetBackend | None:
        """Find a registered backend for imported/legacy models without a profile."""
        with self._lock:
            matches = [
                item for item in self._backends.values()
                if item.profile.kind == kind and item.backend_id == backend_id
            ]
        return sorted(matches, key=lambda item: item.id)[0] if matches else None

    def for_profile(self, profile: TargetProfile, backend_id: str | None = None) -> TargetBackend | None:
        requested = backend_id or profile.default_backend
        with self._lock:
            return self._backends.get((profile.kind, profile.id, requested))


def _make_backend(profile: TargetProfile, resources: ResourceProvider) -> TargetBackend:
    return TargetBackend(
        profile=profile,
        backend_id=profile.default_backend,
        toolchain=toolchain_provider(profile),
        build=build_provider(profile),
        resources=resources,
        flash=flash_provider(profile),
        debug=debug_provider(profile),
    )


DEFAULT_BACKEND_REGISTRY = BackendRegistry(
    (
        _make_backend(HOST_TARGET, NullResourceProvider()),
        _make_backend(STM32_TARGET, CubeMxResourceProvider()),
        TargetBackend(
            profile=G431_TARGET,
            backend_id="g431_gnu_make",
            toolchain=G431GnuToolchainProvider(),
            build=G431MakeBuildProvider(),
            resources=CubeMxResourceProvider(),
            flash=PyOcdFlashProvider(),
            debug=GdbDebugProvider(),
        ),
    )
)


def backend_registry() -> BackendRegistry:
    return DEFAULT_BACKEND_REGISTRY


def resolve_backend(model: Mapping[str, object]) -> TargetBackend | None:
    return DEFAULT_BACKEND_REGISTRY.resolve(model)


def resolve_backend_for_resources(model: Mapping[str, object]) -> TargetBackend | None:
    """Resolve the resource owner for imported/legacy models without a profile."""
    return DEFAULT_BACKEND_REGISTRY.resolve_for_model(model)


def resolve_for_model(model: Mapping[str, object]) -> TargetBackend | None:
    return DEFAULT_BACKEND_REGISTRY.resolve_for_model(model)


def list_backends() -> tuple[TargetBackend, ...]:
    return DEFAULT_BACKEND_REGISTRY.list()


__all__ = [
    "BackendRegistry",
    "DEFAULT_BACKEND_REGISTRY",
    "TargetBackend",
    "backend_registry",
    "list_backends",
    "resolve_backend",
    "resolve_backend_for_resources",
    "resolve_for_model",
]
