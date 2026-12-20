"""目标平台系统的稳定接口。

该包只描述目标语义和本机能力，不把具体工具路径写入工程模型。
构建、烧录和调试 Provider 可以在此基础上逐步接入。
"""

from .targets import (
    HOST_TARGET,
    STM32_TARGET,
    G431_TARGET,
    TargetProfile,
    TargetResolution,
    resolve_target,
    target_diagnostics,
)
from .capabilities import CapabilityDescriptor, OperationStatus, TargetCapabilities, legacy_capability
from .hardware import CommandPlan, GdbDebugProvider, HardwareAuthorization, PyOcdFlashProvider, validate_artifact
from .importers import DEFAULT_IMPORTERS, ImportInspection, ImporterProvider, Stm32ImporterProvider, importer_for_kind
from .g431 import G431GnuToolchainProvider, G431MakeBuildProvider
from .resources import (
    BoardResource,
    CubeMxResourceProvider,
    NullResourceProvider,
    ResourceManifest,
    load_ioc_resources,
    parse_ioc,
    resource_binding_status,
)

from .backend import (
    BackendRegistry,
    DEFAULT_BACKEND_REGISTRY,
    TargetBackend,
    backend_registry,
    list_backends,
    resolve_backend,
    resolve_backend_for_resources,
    resolve_for_model,
)

from .providers import (
    BuildProvider,
    BuildPlan,
    ArtifactRef,
    DebugProvider,
    FlashProvider,
    HostCMakeBuildProvider,
    HostNativeToolchainProvider,
    ProviderReport,
    ResourceProvider,
    ToolchainProvider,
    build_provider,
    debug_provider,
    flash_provider,
    provider_metadata,
    toolchain_provider,
)

__all__ = [
    "HOST_TARGET",
    "STM32_TARGET",
    "G431_TARGET",
    "TargetProfile",
    "TargetResolution",
    "CapabilityDescriptor",
    "OperationStatus",
    "TargetCapabilities",
    "legacy_capability",
    "resolve_target",
    "target_diagnostics",
    "BuildProvider",
    "BuildPlan",
    "ArtifactRef",
    "DebugProvider",
    "FlashProvider",
    "HostCMakeBuildProvider",
    "HostNativeToolchainProvider",
    "ProviderReport",
    "ToolchainProvider",
    "build_provider",
    "debug_provider",
    "flash_provider",
    "provider_metadata",
    "toolchain_provider",
    "ResourceProvider",
    "BoardResource",
    "CubeMxResourceProvider",
    "NullResourceProvider",
    "ResourceManifest",
    "load_ioc_resources",
    "parse_ioc",
    "resource_binding_status",
    "BackendRegistry",
    "DEFAULT_BACKEND_REGISTRY",
    "TargetBackend",
    "backend_registry",
    "list_backends",
    "resolve_backend",
    "resolve_backend_for_resources",
    "resolve_for_model",
    "CommandPlan",
    "GdbDebugProvider",
    "HardwareAuthorization",
    "PyOcdFlashProvider",
    "validate_artifact",
    "ImportInspection",
    "ImporterProvider",
    "Stm32ImporterProvider",
    "DEFAULT_IMPORTERS",
    "importer_for_kind",
    "G431GnuToolchainProvider",
    "G431MakeBuildProvider",
]