"""Read-only resources imported from an external board generator.

CubeMX remains the owner of pin mux, clocks and peripheral initialization.  This
module only turns the stable, human-readable parts of a ``.ioc`` file into a
resource manifest that the Studio/EFW integration layer can inspect and bind to.
It never writes the IOC file and never emits initialization code.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

_PIN_SIGNAL = re.compile(r"^(?P<pin>P[A-Z](?P<number>\d+))\.Signal$")
_PERIPHERAL_SIGNAL = re.compile(r"^(?P<instance>(?:USART|UART|SPI|I2C|ADC|TIM)\d+)(?:_(?P<signal>[A-Z0-9_]+))?$")
_SAFE_ID = re.compile(r"[^a-zA-Z0-9_]+")


def _peripheral_kind(instance: str) -> str:
    prefix = re.match(r"^[A-Z]+", instance)
    return {
        "USART": "uart",
        "UART": "uart",
        "SPI": "spi",
        "I2C": "i2c",
        "ADC": "adc",
        "TIM": "timer",
    }.get(prefix.group(0) if prefix else "", "peripheral")


@dataclass(frozen=True)
class BoardResource:
    id: str
    kind: str
    physical_name: str
    port: str
    pin: int
    signal: str
    label: str = ""
    properties: Mapping[str, str] = field(default_factory=dict)
    configured_by: str = "cubemx"

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "physical_name": self.physical_name,
            "port": self.port,
            "pin": self.pin,
            "signal": self.signal,
            "label": self.label,
            "properties": dict(sorted(self.properties.items())),
            "configured_by": self.configured_by,
        }


@dataclass(frozen=True)
class ResourceManifest:
    source: str | None
    resources: tuple[BoardResource, ...] = ()
    error: str = ""

    @property
    def status(self) -> str:
        if self.error:
            return "error"
        if self.source is None:
            return "not-declared"
        return "available"

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "source": self.source,
            "resources": [item.as_dict() for item in self.resources],
            **({"error": self.error} if self.error else {}),
        }


def _resource_id(label: str, physical_name: str) -> str:
    value = _SAFE_ID.sub("_", label.strip()).strip("_").lower()
    return value or physical_name.lower()


def parse_ioc(text: str, *, source: str = "") -> ResourceManifest:
    """Parse GPIO resource declarations without interpreting CubeMX ownership."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()

    pins: list[tuple[str, str, int]] = []
    for key, signal in values.items():
        match = _PIN_SIGNAL.match(key)
        if match:
            pin = match.group("pin")
            pins.append((pin, signal, int(match.group("number"))))

    resources: list[BoardResource] = []
    used_ids: dict[str, int] = {}
    for physical_name, signal, pin_number in sorted(pins):
        if not signal.startswith("GPIO_"):
            continue
        prefix = f"{physical_name}."
        properties = {
            key[len(prefix):]: value
            for key, value in values.items()
            if key.startswith(prefix) and key != f"{prefix}Signal"
        }
        label = properties.get("GPIO_Label", "")
        base_id = _resource_id(label, physical_name)
        used_ids[base_id] = used_ids.get(base_id, 0) + 1
        identifier = base_id if used_ids[base_id] == 1 else f"{base_id}_{used_ids[base_id]}"
        kind = {
            "GPIO_Input": "gpio_input",
            "GPIO_Output": "gpio_output",
            "GPIO_EXTI": "gpio_interrupt",
        }.get(signal, "gpio")
        resources.append(
            BoardResource(
                id=identifier,
                kind=kind,
                physical_name=physical_name,
                port=physical_name[:-len(str(pin_number))],
                pin=pin_number,
                signal=signal,
                label=label,
                properties=properties,
            )
        )

    # Peripheral records are a read-only index over CubeMX's own declarations.
    # Pin signals are linked by name; no initialization code or inferred defaults
    # are produced here.
    peripheral_pins: dict[str, dict[str, str]] = {}
    for physical_name, signal, _pin_number in sorted(pins):
        match = _PERIPHERAL_SIGNAL.fullmatch(signal)
        if match and match.group("instance"):
            instance = match.group("instance")
            peripheral_pins.setdefault(instance, {})[match.group("signal") or "signal"] = physical_name
    instances: set[str] = set(peripheral_pins)
    for key in values:
        if "." not in key:
            continue
        instance, _field = key.split(".", 1)
        if _PERIPHERAL_SIGNAL.fullmatch(instance):
            instances.add(instance)
    for instance in sorted(instances):
        prefix = f"{instance}."
        properties = {
            key[len(prefix):]: value
            for key, value in values.items()
            if key.startswith(prefix)
        }
        for signal_name, physical_name in sorted(peripheral_pins.get(instance, {}).items()):
            properties[f"pin_{signal_name.lower()}"] = physical_name
        base_id = _resource_id(instance, instance)
        used_ids[base_id] = used_ids.get(base_id, 0) + 1
        identifier = base_id if used_ids[base_id] == 1 else f"{base_id}_{used_ids[base_id]}"
        resources.append(
            BoardResource(
                id=identifier,
                kind=_peripheral_kind(instance),
                physical_name=instance,
                port="",
                pin=-1,
                signal=instance,
                properties=properties,
            )
        )
    return ResourceManifest(source=source or None, resources=tuple(resources))


def resource_binding_status(
    manifest: ResourceManifest | None,
    resource_id: str,
    resource_kind: str,
) -> tuple[bool, str]:
    """Validate a logical resource reference without changing external ownership."""
    if manifest is None or manifest.source is None:
        return False, "项目未声明 platform.ioc，无法解析外部硬件资源"
    if manifest.error:
        return False, manifest.error
    resource = next((item for item in manifest.resources if item.id == resource_id), None)
    if resource is None:
        return False, f"CubeMX 资源不存在：{resource_id}"
    if resource.kind != resource_kind:
        return False, f"资源 {resource_id} 类型是 {resource.kind}，需要 {resource_kind}"
    return True, ""


def load_ioc_resources(root: Path, model: Mapping[str, object]) -> ResourceManifest:
    """Load the project-declared CubeMX IOC as a read-only resource source."""
    platform = model.get("platform")
    platform = platform if isinstance(platform, Mapping) else {}
    declared = platform.get("ioc")
    if not isinstance(declared, str) or not declared:
        return ResourceManifest(source=None)
    relative = Path(declared)
    if relative.is_absolute() or ".." in relative.parts:
        return ResourceManifest(source=declared, error="platform.ioc 必须是项目内相对路径")
    path = (root / relative).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return ResourceManifest(source=declared, error="platform.ioc 必须位于项目目录内")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        return ResourceManifest(source=declared, error=f"CubeMX IOC 无法读取：{error}")
    return parse_ioc(text, source=declared)


class NullResourceProvider:
    """Resource provider for targets without a declared external board source."""

    id = "none"

    def load(self, root: Path, model: Mapping[str, object]) -> ResourceManifest:
        return ResourceManifest(source=None)


class CubeMxResourceProvider:
    """Read-only CubeMX IOC resource provider used by the STM32 backend."""

    id = "cubemx_ioc"

    def load(self, root: Path, model: Mapping[str, object]) -> ResourceManifest:
        return load_ioc_resources(root, model)


__all__ = [
    "BoardResource",
    "CubeMxResourceProvider",
    "NullResourceProvider",
    "ResourceManifest",
    "load_ioc_resources",
    "parse_ioc",
    "resource_binding_status",
]
