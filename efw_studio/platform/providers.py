"""Target-platform provider contracts and the first metadata providers.

Providers deliberately do not own project semantics or component execution. They
answer how a resolved target can be inspected, built, flashed, or debugged. The
initial providers are facades over the existing Host/Keil paths; they do not
launch tools by themselves.
"""
from __future__ import annotations

import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TYPE_CHECKING

from .targets import TargetProfile

if TYPE_CHECKING:
    from .resources import ResourceManifest


@dataclass(frozen=True)
class ProviderReport:
    """Machine-readable provider result used by doctor and future orchestration."""

    ok: bool
    status: str
    provider: str
    message: str = ""
    error_code: str = ""
    data: Mapping[str, object] = field(default_factory=dict)
    abi: str = ""
    version: str = ""
    operations: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "status": self.status,
            "provider": self.provider,
            "message": self.message,
            "error_code": self.error_code,
            "data": dict(self.data),
            "abi": self.abi,
            "version": self.version,
            "operations": list(self.operations),
        }


@dataclass(frozen=True)
class ArtifactRef:
    """Target-neutral description of a build output.

    ``kind``/``paths`` remain the original compatibility fields.  ``format``
    and ``role`` let flash/debug/run consumers select artifacts without knowing
    platform-specific filenames.
    """

    name: str
    kind: str
    paths: tuple[str, ...]
    required: bool = True
    format: str = ""
    role: str = ""
    metadata: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        payload = {
            "name": self.name,
            "kind": self.kind,
            "paths": list(self.paths),
            "required": self.required,
        }
        if self.format:
            payload["format"] = self.format
        if self.role:
            payload["role"] = self.role
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload


@dataclass(frozen=True)
class BuildPlan:
    """Commands and declared outputs selected by a BuildProvider."""

    configure: tuple[str, ...]
    build: tuple[str, ...]
    artifacts: tuple[ArtifactRef, ...] = ()
    # Provider-owned identity, not a command fragment or a release verdict.
    # Empty preserves the serialized contract for providers without variants.
    variant: str = ""

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "configure": list(self.configure),
            "build": list(self.build),
            "artifacts": [item.as_dict() for item in self.artifacts],
        }
        if self.variant:
            payload["variant"] = self.variant
        return payload


class ToolchainProvider(Protocol):
    id: str

    def inspect(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        """Discover or inspect the target toolchain without mutating the project."""


class BuildProvider(Protocol):
    id: str

    def supports(self, operation: str) -> bool:
        """Whether this provider can execute an operation in Studio."""

    def preflight(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        """Validate provider prerequisites without starting a build."""

    def plan(self, root: Path, model: Mapping[str, object], runtime_root: Path) -> BuildPlan:
        """Select commands and target-neutral artifacts for a build."""

class SoftwareProvenanceProvider(Protocol):
    id: str

    def audit(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        """Return read-only build provenance and protected release status."""

    def release_gate(self, root: Path, model: Mapping[str, object], artifact: Path) -> ProviderReport:
        """Verify an artifact against the protected release identity."""


class ResourceProvider(Protocol):
    id: str

    def load(self, root: Path, model: Mapping[str, object]) -> "ResourceManifest":
        """Load an external resource manifest without mutating the project."""


class FlashProvider(Protocol):
    id: str

    def probe(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        """Report whether a deployable device/provider is available."""

    def preflight(self, root: Path, model: Mapping[str, object], artifact: Path) -> ProviderReport:
        """Validate the artifact and device without executing a destructive action."""

    def plan(self, root: Path, model: Mapping[str, object], artifact: Path,
             probe_id: str | None = None) -> object:
        """Return a tokenized destructive plan or a ProviderReport blocker."""

    def execute(self, plan: object, authorization: object) -> ProviderReport:
        """Execute only after the caller supplies explicit authorization."""


class DebugProvider(Protocol):
    id: str

    def probe(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        """Report whether a debug session can be created."""

    def plan(self, root: Path, model: Mapping[str, object], elf: Path) -> object:
        """Return a non-destructive tokenized debug plan or a blocker."""


@dataclass(frozen=True)
class MetadataToolchainProvider:
    id: str
    status: str
    message: str

    def inspect(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        return ProviderReport(
            ok=self.status in {"implemented", "external"},
            status=self.status,
            provider=self.id,
            message=self.message,
        )


@dataclass(frozen=True)
class HostNativeToolchainProvider:
    id: str = "host_native"
    status: str = "implemented"

    def inspect(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        cmake = shutil.which("cmake")
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang") or shutil.which("cl")
        return ProviderReport(
            ok=cmake is not None,
            status="ready" if cmake is not None else "tooling-missing",
            provider=self.id,
            message=("Host CMake 与编译器可发现" if cmake is not None else "未找到 cmake"),
            error_code="" if cmake is not None else "TOOLING",
            data={"cmake": cmake, "compiler": compiler},
        )


@dataclass(frozen=True)
class KeilExternalBuildProvider:
    """STM32 Keil project built outside Studio; doctor checks stay read-only."""

    id: str = "keil_external"
    status: str = "external"
    operations: frozenset[str] = frozenset()
    message: str = "Keil 工程由外部 Keil 工作流构建"

    def supports(self, operation: str) -> bool:
        return operation in self.operations

    def preflight(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        return ProviderReport(
            ok=True,
            status=self.status,
            provider=self.id,
            message=self.message,
        )

    def doctor_checks(self, root: Path, model: Mapping[str, object], build: Mapping[str, object],
                      platform: Mapping[str, object], checks: list[dict], check) -> dict[str, object]:
        from .stm32 import keil_checks

        checks.append({"id": "toolchain.cmake", "status": "skipped", "severity": "skipped",
                       "message": "STM32/Keil 工程不使用 CMake", "hint": ""})
        checks.append({"id": "toolchain.compiler", "status": "skipped", "severity": "skipped",
                       "message": "STM32/Keil 工程由 Keil 构建", "hint": ""})
        info = keil_checks(root, model, build, platform, checks, check)
        checks.append({"id": "generated.entry", "status": "skipped", "severity": "skipped",
                       "message": "STM32 不生成宿主入口", "hint": ""})
        return dict(info)


@dataclass(frozen=True)
class HostCMakeBuildProvider:
    """Preflight facade for the existing Studio-managed Host build path."""

    id: str = "host_cmake"
    status: str = "implemented"
    operations: frozenset[str] = frozenset({"build", "run"})

    def supports(self, operation: str) -> bool:
        return operation in self.operations

    def preflight(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        generated = root / "generated"
        required = ("CMakeLists.txt", "efw_app.c", "efw_slots.c", "efw_generated.h", "efw_slots.h")
        missing = [name for name in required if not (generated / name).is_file()]
        if not missing and (generated / "CMakeLists.txt").is_file():
            cmake_text = (generated / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
            if "efw_host_main.c" in cmake_text and not (generated / "efw_host_main.c").is_file():
                missing.append("efw_host_main.c")
        if missing:
            return ProviderReport(
                ok=False,
                status="missing-artifact",
                provider=self.id,
                message=f"缺少 generated/{missing[0]}：请先执行“生成”",
                error_code="NOT_FOUND",
                data={"missing": tuple(missing)},
            )
        cmake = shutil.which("cmake")
        if cmake is None:
            return ProviderReport(
                ok=False,
                status="tooling-missing",
                provider=self.id,
                message="未找到 cmake。请先安装 cmake 与 C 编译器（例如 sudo apt install cmake build-essential）",
                error_code="TOOLING",
            )
        return ProviderReport(
            ok=True,
            status="ready",
            provider=self.id,
            message="Host CMake 构建前置条件满足",
            data={"cmake": cmake},
        )

    def generated_artifacts(self, build_inputs: object) -> tuple[tuple[object, ...], tuple[object, ...]]:
        """Target-owned build entry files that accompany compiler-generated C."""
        from .host import build_artifacts

        return build_artifacts(build_inputs)  # type: ignore[arg-type]

    def doctor_checks(self, root: Path, model: Mapping[str, object], build: Mapping[str, object],
                      platform: Mapping[str, object], checks: list[dict], check) -> dict[str, object]:
        """Backend-owned toolchain/entry checks for the generic doctor."""
        toolchain = HostNativeToolchainProvider().inspect(root, model)
        cmake = toolchain.data.get("cmake")
        compiler = toolchain.data.get("compiler")
        check(checks, "toolchain.cmake", cmake is not None, f"cmake={cmake or '未找到'}", "安装 cmake 3.16+")
        check(
            checks,
            "toolchain.compiler",
            compiler is not None,
            f"compiler={compiler or '未找到'}",
            "安装 gcc/clang 或从 Visual Studio 开发者命令行启动",
            severity="warning",
        )
        entry = root / "generated"
        check(
            checks,
            "generated.entry",
            (entry / "CMakeLists.txt").is_file() and (entry / "efw_app.c").is_file() and (entry / "efw_slots.c").is_file(),
            "generated/ 构建入口",
            "先在 Studio 执行“生成预览 → 提交生成”",
        )
        return {}

    def plan(self, root: Path, model: Mapping[str, object], runtime_root: Path) -> BuildPlan:
        build = model.get("build") if isinstance(model.get("build"), Mapping) else {}
        configuration = str(build.get("configuration") or "Debug")
        generated = root / "generated"
        build_root = root / "build"
        project_name = str(model.get("name") or root.name)
        target_name = re.sub(r"[^A-Za-z0-9_]", "_", project_name)
        if not target_name or target_name[0].isdigit():
            target_name = f"efw_{target_name or 'app'}"
        return BuildPlan(
            configure=(
                "cmake", "-S", str(generated), "-B", str(build_root),
                f"-DCMAKE_BUILD_TYPE={configuration}", f"-DEFW_ROOT={runtime_root}",
            ),
            build=("cmake", "--build", str(build_root)),
            artifacts=(
                ArtifactRef(
                    name="executable",
                    kind="executable",
                    paths=(f"build/bin/{target_name}", f"build/bin/{target_name}.exe"),
                    format="executable",
                    role="run",
                ),
            ),
        )


@dataclass(frozen=True)
class MetadataCapabilityProvider:
    id: str
    status: str
    message: str

    def probe(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        return ProviderReport(
            ok=self.status == "implemented",
            status=self.status,
            provider=self.id,
            message=self.message,
        )


HOST_TOOLCHAIN = HostNativeToolchainProvider()
HOST_BUILD = HostCMakeBuildProvider()
STM32_TOOLCHAIN = MetadataToolchainProvider(
    id="keil_ac6",
    status="external",
    message="通过 Keil/Arm Compiler 6 工程检查；Studio 当前不启动 Keil",
)
STM32_BUILD = KeilExternalBuildProvider()
UNSUPPORTED_FLASH = MetadataCapabilityProvider(
    id="unsupported",
    status="unsupported",
    message="该目标没有 Studio 烧录 Provider",
)
DEFERRED_CAPABILITY = MetadataCapabilityProvider(
    id="deferred",
    status="deferred",
    message="Provider 契约已保留，但尚未实现",
)

_TOOLCHAINS = {provider.id: provider for provider in (HOST_TOOLCHAIN, STM32_TOOLCHAIN)}
_BUILDS = {provider.id: provider for provider in (HOST_BUILD, STM32_BUILD)}
_CAPABILITIES = {provider.id: provider for provider in (UNSUPPORTED_FLASH, DEFERRED_CAPABILITY)}


def toolchain_provider(target: TargetProfile) -> ToolchainProvider | None:
    if target.toolchain_provider == "arm_gnu":
        from .g431 import G431GnuToolchainProvider
        return G431GnuToolchainProvider()
    return _TOOLCHAINS.get(target.toolchain_provider)


def build_provider(target: TargetProfile) -> BuildProvider | None:
    if target.build_provider == "g431_gnu_make":
        from .g431 import G431MakeBuildProvider
        return G431MakeBuildProvider()
    return _BUILDS.get(target.build_provider)


def flash_provider(target: TargetProfile) -> FlashProvider | None:
    if target.flash_provider == "pyocd":
        from .hardware import PyOcdFlashProvider
        return PyOcdFlashProvider()
    return _CAPABILITIES.get(target.flash_provider)


def debug_provider(target: TargetProfile) -> DebugProvider | None:
    if target.debug_provider == "arm_gdb":
        from .hardware import GdbDebugProvider
        return GdbDebugProvider()
    return _CAPABILITIES.get(target.debug_provider)


def provider_metadata(target: TargetProfile) -> dict[str, object]:
    """Return stable provider/capability metadata for doctor and discovery APIs."""
    toolchain = toolchain_provider(target)
    build = build_provider(target)
    flash = flash_provider(target)
    debug = debug_provider(target)
    return {
        "toolchain": {
            "id": target.toolchain_provider,
            "status": getattr(toolchain, "status", "unsupported"),
        },
        "build": {
            "id": target.build_provider,
            "status": getattr(build, "status", "unsupported"),
            "operations": sorted(getattr(build, "operations", ())),
        },
        "flash": {
            "id": target.flash_provider or None,
            "status": getattr(flash, "status", "unsupported"),
        },
        "debug": {
            "id": target.debug_provider or None,
            "status": getattr(debug, "status", "unsupported"),
        },
    }


__all__ = [
    "BuildProvider",
    "BuildPlan",
    "ArtifactRef",
    "DebugProvider",
    "FlashProvider",
    "HostCMakeBuildProvider",
    "HostNativeToolchainProvider",
    "ProviderReport",
    "ResourceProvider",
    "ToolchainProvider",
    "build_provider",
    "debug_provider",
    "flash_provider",
    "provider_metadata",
    "toolchain_provider",
]
