"""Structured target capability and operation status contracts."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


CapabilityState = str


@dataclass(frozen=True)
class CapabilityDescriptor:
    """A target capability with ABI and local-provider state."""

    id: str
    abi: str = ""
    version: str = ""
    status: CapabilityState = "available"
    provider: str = ""
    data: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "abi": self.abi or None,
            "version": self.version or None,
            "status": self.status,
            "provider": self.provider or None,
            "data": dict(self.data),
        }


@dataclass(frozen=True)
class OperationStatus:
    """Whether a target operation is supported and ready on this machine."""

    operation: str
    supported: bool
    status: str
    provider: str = ""
    reason: str = ""
    data: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "operation": self.operation,
            "supported": self.supported,
            "status": self.status,
            "provider": self.provider or None,
            "reason": self.reason or None,
            "data": dict(self.data),
        }


@dataclass(frozen=True)
class TargetCapabilities:
    """Structured capability view exposed by a resolved TargetBackend."""

    target_id: str
    backend: str
    capabilities: tuple[CapabilityDescriptor, ...] = ()
    operations: tuple[OperationStatus, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "target_id": self.target_id,
            "backend": self.backend,
            "capabilities": [item.as_dict() for item in self.capabilities],
            "operations": [item.as_dict() for item in self.operations],
        }


def legacy_capability(
    capability_id: str,
    *,
    provider: str = "",
    status: str = "available",
) -> CapabilityDescriptor:
    """Map the old string capability form to the structured contract."""
    return CapabilityDescriptor(
        id=capability_id,
        abi="efw.capability.v1",
        version="1",
        status=status,
        provider=provider,
    )


__all__ = [
    "CapabilityDescriptor",
    "OperationStatus",
    "TargetCapabilities",
    "legacy_capability",
]
