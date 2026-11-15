"""从 STM32CubeMX（.ioc）或 Keil 工程原地导入 efw.project.json。

只读取工程元数据与文件布局，不复制、不改写 CubeMX / Keil 文件；
已启用外设映射为 HAL 组件实例，引脚与时钟仍由 CubeMX 维护。
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import errors as E
from . import model
from .catalog import Catalog, find_efw_root
from .errors import StudioError, issue, pointer
from .model import PROJECT_NAME, write_json_atomic

# 常见 STM32 型号容量（Flash / RAM，KB）。未收录型号需显式传 --flash/--ram。
_MEMORY = {
    "stm32f030c8": (64, 8),
    "stm32f103c6": (32, 10),
    "stm32f103c8": (64, 20),
    "stm32f103cb": (128, 20),
    "stm32f103r8": (64, 20),
    "stm32f103rb": (128, 20),
    "stm32f103rc": (256, 48),
    "stm32f103re": (512, 64),
    "stm32f103vc": (256, 48),
    "stm32f103ve": (512, 64),
    "stm32f103zc": (256, 48),
    "stm32f103ze": (512, 64),
    "stm32f401cc": (256, 64),
    "stm32f407ve": (512, 128),
    "stm32f407vg": (1024, 192),
}

# 型号第 6-7 位（stm32f103c8 → f1）对应的内核。
_CORE = {
    "f0": "cortex-m0",
    "f1": "cortex-m3",
    "f3": "cortex-m4",
    "f4": "cortex-m4",
    "g4": "cortex-m4",
    "l4": "cortex-m4",
    "f7": "cortex-m7",
    "h7": "cortex-m7",
}

_PLATFORM_CANDIDATES = (
    ("efw_platform_stm32_init", "efw_stm32_platform.h"),
    ("efw_platform_board_init", "efw_board.h"),
)

# CubeMX 里的系统项，不算用户外设。
_SYSTEM_IPS = {"NVIC", "RCC", "SYS", "DBGMCU"}

_IP_KINDS = (
    ("USART", "uart"),
    ("UART", "uart"),
    ("LPUART", "uart"),
    ("I2C", "i2c"),
    ("SPI", "spi"),
    ("TIM", "timer"),
    ("ADC", "adc"),
    ("DAC", "dac"),
    ("CAN", "can"),
    ("USB", "usb"),
    ("ETH", "eth"),
    ("IWDG", "watchdog"),
    ("WWDG", "watchdog"),
)

# 外设类别 → catalog 组件类型；未列出的类别（DAC/CAN/USB 等）只给提示，不生成组件。
_IP_COMPONENTS = {
    "uart": "hal.uart",
    "i2c": "hal.i2c",
    "spi": "hal.spi",
    "adc": "hal.adc",
    "timer": "hal.timer",
}


def _read_ioc(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _ip_kind(name: str) -> str:
    for prefix, kind in _IP_KINDS:
        if name.startswith(prefix):
            return kind
    return "other"


def _parse_hardware(values: dict[str, str]) -> dict:
    """只读清单：CubeMX 已启用的外设与已配置引脚，不生成组件。"""
    peripherals = []
    pins = []
    for key, value in values.items():
        if re.fullmatch(r"Mcu\.IP\d+", key):
            if value in _SYSTEM_IPS:
                continue
            peripherals.append({"id": value, "kind": _ip_kind(value)})
        elif re.fullmatch(r"Mcu\.Pin\d+", key):
            pins.append(
                {
                    "pin": value,
                    "signal": values.get(f"{value}.Signal", ""),
                    "label": values.get(f"{value}.GPIO_Label", ""),
                }
            )
    peripherals.sort(key=lambda item: item["id"])
    pins.sort(key=lambda item: item["pin"])
    return {"peripherals": peripherals, "pins": pins}


def _component_for(name: str, kind: str, values: dict[str, str]) -> dict | None:
    """单个外设 → 组件实例；无法映射时返回 None。"""
    suffix = re.search(r"(\d+)$", name)
    bus_id = int(suffix.group(1)) if suffix else 0
    if kind == "timer":
        # CubeMX 用 Channel-PWM* 键区分 PWM 输出；EncoderMode 等其他用途按通用定时器处理
        is_pwm = any(key.startswith(f"{name}.Channel-PWM") for key in values)
        prefix, type_id = ("pwm", "hal.pwm") if is_pwm else ("tim", "hal.timer")
        return {"id": f"{prefix}{bus_id}", "type": type_id, "params": {"bus_id": bus_id}}
    type_id = _IP_COMPONENTS.get(kind)
    if type_id is None:
        return None
    return {"id": f"{kind}{bus_id}", "type": type_id, "params": {"bus_id": bus_id}}


def _gpio_component(pin: dict, used: set[str]) -> dict | None:
    """带 GPIO_Label 的引脚 → hal.gpio 实例；只记端口与引脚号。"""
    label = pin["label"]
    match = re.fullmatch(r"P([A-K])(\d{1,2})", pin["pin"], re.IGNORECASE)
    if not label or not match:
        return None
    port, number = match.group(1).upper(), int(match.group(2))
    if number > 15:
        return None
    base = re.sub(r"[^a-z0-9_]+", "_", label.strip().lower()).strip("_")
    if not base or base[0].isdigit():
        base = f"gpio_{port.lower()}{number}"
    component_id, suffix = base, 2
    while component_id in used:
        component_id = f"{base}_{suffix}"
        suffix += 1
    used.add(component_id)
    return {
        "id": component_id,
        "type": "hal.gpio",
        "params": {"port": port, "pin": number},
    }


def _map_components(values: dict[str, str], hardware: dict) -> tuple[list[dict], list[dict]]:
    """把已启用外设与带标签的 GPIO 引脚映射为 HAL 组件实例。"""
    components: list[dict] = []
    unmapped: list[str] = []
    for item in hardware["peripherals"]:
        component = _component_for(item["id"], item["kind"], values)
        if component is None:
            unmapped.append(item["id"])
        else:
            components.append(component)

    used = {item["id"] for item in components}
    unlabeled = 0
    for pin in hardware["pins"]:
        if not pin["signal"].startswith("GPIO_"):
            continue
        component = _gpio_component(pin, used)
        if component is None:
            unlabeled += 1
        else:
            components.append(component)

    warnings: list[dict] = []
    if unmapped:
        warnings.append(
            {
                "code": E.HARDWARE_UNMAPPED,
                "path": "components",
                "message": "catalog 暂无对应类型，未生成组件：" + "、".join(unmapped),
                "hint": "需要时用 efw add --type hal.custom --id <name> 手工建实例",
                "severity": "warning",
            }
        )
    if unlabeled:
        warnings.append(
            {
                "code": E.HARDWARE_UNMAPPED,
                "path": "components",
                "message": f"{unlabeled} 个 GPIO 引脚没有 GPIO_Label，未生成组件",
                "hint": "在 CubeMX 里给引脚加标签，或 efw add --type hal.gpio --id <name>",
                "severity": "warning",
            }
        )
    return components, warnings


def _capacity(components: list[dict], catalog: Catalog) -> dict[str, int]:
    """映射出的 HAL 实例超过库默认容量时，写入等量的 capacity.hals。"""
    hal_count = sum(1 for item in components if item["type"].startswith("hal."))
    limit = catalog.config_defaults().get("EFW_MAX_HALS", 16)
    if hal_count <= limit:
        return {}
    return {"hals": (hal_count + 7) // 8 * 8}


def _read_keil(uvprojx: Path | None) -> dict[str, str]:
    if uvprojx is None:
        return {}
    try:
        root = ET.parse(uvprojx).getroot()
    except (ET.ParseError, OSError):
        return {}
    return {
        "device": (root.findtext(".//Device") or "").strip(),
        "target": (root.findtext(".//TargetName") or "").strip(),
    }


def _find_root(path: str) -> tuple[Path, Path | None, Path | None]:
    candidate = Path(path).expanduser().resolve()
    if candidate.is_file():
        if candidate.suffix.lower() == ".ioc":
            root = candidate.parent
        elif candidate.suffix.lower() == ".uvprojx":
            root = candidate.parent.parent if candidate.parent.name.lower() in {"mdk-arm", "mdk"} else candidate.parent
        else:
            raise StudioError(
                E.BAD_USAGE,
                f"导入路径必须是工程目录、.ioc 或 .uvprojx：{path}",
                exit_code=E.EXIT_USAGE,
            )
    elif candidate.is_dir():
        root = candidate
        if candidate.name.lower() in {"mdk-arm", "mdk"} and (candidate.parent / "Core").is_dir():
            root = candidate.parent
    else:
        raise StudioError(
            E.BAD_USAGE,
            f"导入路径不存在：{path}",
            hint="efw import <工程目录|.ioc|.uvprojx>",
            exit_code=E.EXIT_USAGE,
        )
    ioc = next(iter(sorted(root.glob("*.ioc"))), None)
    uvprojx = next(iter(sorted(root.glob("MDK-ARM/*.uvprojx"))), None)
    if uvprojx is None:
        uvprojx = next(iter(sorted(root.glob("*.uvprojx"))), None)
    if ioc is None and uvprojx is None:
        raise StudioError(
            E.BAD_USAGE,
            "未找到 .ioc 或 .uvprojx：请选择 CubeMX / Keil 工程根目录",
            hint="efw import <工程目录>",
            exit_code=E.EXIT_USAGE,
        )
    return root, ioc, uvprojx


def _normalize_mcu(raw: str) -> str:
    # CubeMX 对多型号工程会写 STM32F103C(8-B)Tx，取括号内第一项还原基准型号。
    raw = re.sub(r"\(([^)-]+)(?:-[^)]*)?\)", r"\1", raw)
    match = re.search(r"(stm32[a-z]\d{3}[a-z][a-z0-9])", raw.lower())
    if not match:
        raise StudioError(
            E.TARGET_UNSUPPORTED,
            f"无法从 {raw!r} 识别 STM32 型号",
            hint="用 --mcu 指定型号，如 stm32f103c8",
        )
    return match.group(1)


def _normalize_name(raw: str, fallback: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_]", "_", raw or fallback).lower().strip("_")
    if not name or not name[0].isalpha():
        name = f"stm32_{name}" if name else "stm32_project"
    return name[:24]


def _efw_path(efw_root: Path, root: Path) -> str:
    return model.relative_posix(efw_root, root)


def _find_app(root: Path, explicit: str | None) -> str:
    if explicit:
        relative = Path(explicit)
        if relative.is_absolute() or ".." in relative.parts:
            raise StudioError(
                E.PATH_INVALID,
                f"--app 必须是工程内的相对路径：{explicit!r}",
                path=pointer("sources", "app"),
                exit_code=E.EXIT_USAGE,
            )
        if not (root / relative).is_file():
            raise StudioError(
                E.SOURCE_MISSING,
                f"应用入口不存在：{explicit}",
                path=pointer("sources", "app"),
                exit_code=E.EXIT_USAGE,
            )
        return relative.as_posix()
    for candidate in ("Core/Src/main.c", "Src/main.c"):
        if (root / candidate).is_file():
            return candidate
    raise StudioError(
        E.SOURCE_MISSING,
        "未找到 main.c：请用 --app 指定应用入口",
        path=pointer("sources", "app"),
        hint="efw import --app Core/Src/main.c",
    )


def _detect_platform_init(root: Path) -> tuple[str | None, str | None]:
    pattern = re.compile(r"\befw_status_t\s+(efw_platform_[a-z0-9_]+)\s*\(\s*void\s*\)")
    found: set[str] = set()
    for path in sorted(root.glob("Core/Src/**/*.c")) + sorted(root.glob("Src/**/*.c")):
        try:
            found.update(pattern.findall(path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    for symbol, header in _PLATFORM_CANDIDATES:
        if symbol in found:
            return symbol, header
    return None, None


def import_stm32(
    path: str = ".",
    *,
    name: str | None = None,
    mcu: str | None = None,
    core: str | None = None,
    flash: int | None = None,
    ram: int | None = None,
    app: str | None = None,
) -> dict:
    root, ioc, uvprojx = _find_root(path)
    manifest = root / PROJECT_NAME
    if manifest.exists():
        raise StudioError(
            E.SCHEMA_INVALID,
            f"{root.name} 已存在 {PROJECT_NAME}",
            path=pointer(),
            hint="直接编辑现有工程，或先删除该文件",
        )

    ioc_values = _read_ioc(ioc) if ioc else {}
    keil_values = _read_keil(uvprojx)
    raw_mcu = mcu or (
        ioc_values.get("Mcu.Name")
        or ioc_values.get("ProjectManager.DeviceId")
        or keil_values.get("device", "")
    )
    if not raw_mcu:
        raise StudioError(
            E.TARGET_UNSUPPORTED,
            "工程里没有芯片型号：.ioc 缺少 Mcu.Name，Keil 工程缺少 Device",
            hint="用 --mcu 指定型号，如 stm32f103c8",
        )
    part = _normalize_mcu(raw_mcu)
    default_core = _CORE.get(part[5:7])
    default_memory = _MEMORY.get(part)
    if core is None and default_core is None:
        raise StudioError(
            E.TARGET_UNSUPPORTED,
            f"未收录 {part} 的内核",
            hint="用 --core cortex-m0/m3/m4/m7 显式指定",
        )
    if default_memory is None and (flash is None or ram is None):
        raise StudioError(
            E.TARGET_UNSUPPORTED,
            f"未收录 {part} 的 Flash/RAM 容量",
            hint="用 --flash <KB> --ram <KB> 显式指定",
        )

    app_path = _find_app(root, app)
    platform_init, platform_header = _detect_platform_init(root)
    warnings: list[dict] = []
    if platform_init is None:
        platform_init = model.DEFAULT_PLATFORM_INIT
        platform_header = model.DEFAULT_PLATFORM_HEADER
        warnings.append(
            {
                "code": E.SOURCE_MISSING,
                "path": "sources.platform_init",
                "message": "未找到板级生命周期入口，回退到 efw_platform_host_init",
                "hint": "给工程加入板级初始化实现，或修改 sources.platform_init",
                "severity": "warning",
            }
        )

    efw_root = find_efw_root(root)
    catalog = Catalog.load(efw_root)
    hardware = _parse_hardware(ioc_values)
    components, hardware_warnings = _map_components(ioc_values, hardware)
    warnings.extend(hardware_warnings)
    capacity = _capacity(components, catalog)
    data = {
        "schema": model.SUPPORTED_SCHEMA,
        "generator": "efw-studio import",
        "name": _normalize_name(
            name or ioc_values.get("ProjectManager.ProjectName", ""), root.name
        ),
        "efw": {
            "path": _efw_path(efw_root, root),
            "version": catalog.version,
        },
        "target": {
            "mcu": part,
            "core": core or default_core,
            "toolchain": model.TARGET_TOOLCHAIN,
            "flash_kb": flash if flash is not None else default_memory[0],
            "ram_kb": ram if ram is not None else default_memory[1],
        },
        "sources": {
            "app": app_path,
            "generated_dir": "generated",
            "include_dirs": [item for item in ("Core/Inc", "Inc") if (root / item).is_dir()],
            "platform_init": platform_init,
            "platform_header": platform_header,
        },
        "components": components,
    }
    if capacity:
        data["capacity"] = capacity
    write_json_atomic(manifest, data)
    return {
        "name": data["name"],
        "project": PROJECT_NAME,
        "target": data["target"],
        "sources": data["sources"],
        "ioc": ioc.relative_to(root).as_posix() if ioc else None,
        "keil_project": uvprojx.relative_to(root).as_posix() if uvprojx else None,
        "hardware": hardware,
        "components": components,
        "capacity": capacity,
        "warnings": warnings,
    }


# ---------------------------------------------------------------- 引脚同步


def find_ioc(root: Path) -> Path | None:
    """工程根目录下的 .ioc（多个时取排序第一个）。"""
    return next(iter(sorted(root.glob("*.ioc"))), None)


def _pin_key(pin_name: str) -> tuple[str, int] | None:
    match = re.fullmatch(r"P([A-K])(\d{1,2})", pin_name.strip(), re.IGNORECASE)
    if not match:
        return None
    number = int(match.group(2))
    if number > 15:
        return None
    return match.group(1).upper(), number


def _label_id(label: str, port: str, number: int) -> str:
    base = re.sub(r"[^a-z0-9_]+", "_", label.strip().lower()).strip("_")
    if not base or base[0].isdigit():
        base = f"gpio_{port.lower()}{number}"
    return base


def _labeled_pins(hardware: dict) -> list[dict]:
    """带 GPIO_Label 的 GPIO 引脚，按引脚名排序。"""
    items = []
    for pin in hardware["pins"]:
        if not pin["signal"].startswith("GPIO_") or not pin["label"]:
            continue
        parsed = _pin_key(pin["pin"])
        if parsed is None:
            continue
        port, number = parsed
        items.append(
            {
                "id": _label_id(pin["label"], port, number),
                "label": pin["label"],
                "port": port,
                "pin": number,
            }
        )
    return items


def sync_stm32(path: str = ".") -> dict:
    """按现有 .ioc 刷新引脚与外设组件，不重建工程、不动用户手写的组件。"""
    root, ioc, _ = _find_root(path)
    manifest = root / PROJECT_NAME
    if not manifest.is_file():
        raise StudioError(
            E.SCHEMA_INVALID,
            f"{root.name} 里没有 {PROJECT_NAME}",
            hint="先运行 efw import 创建工程",
        )
    if ioc is None:
        raise StudioError(
            E.BAD_USAGE,
            f"{root.name} 里没有 .ioc，无法同步引脚",
            hint="同步只适用于 CubeMX 工程；手写声明的引脚不会被改动",
            exit_code=E.EXIT_USAGE,
        )

    data = json.loads(manifest.read_text(encoding="utf-8"))
    components: list[dict] = data.get("components") or []
    values = _read_ioc(ioc)
    hardware = _parse_hardware(values)
    changes: list[dict] = []
    warnings: list[dict] = []

    gpio_pos = {
        item.get("id"): pos
        for pos, item in enumerate(components)
        if item.get("type") == "hal.gpio"
    }
    pin_index: dict[tuple[str, int], str] = {}
    for component_id, pos in gpio_pos.items():
        params = components[pos].get("params") or {}
        pin_index.setdefault((params.get("port"), params.get("pin")), component_id)
    matched: set[str] = set()

    for want in _labeled_pins(hardware):
        pin = (want["port"], want["pin"])
        occupied = pin_index.get(pin)
        if occupied is not None and occupied not in matched:
            matched.add(occupied)  # 物理引脚已声明，标签改名不影响绑定
            continue
        pos = gpio_pos.get(want["id"])
        if pos is not None and want["id"] not in matched:
            component = components[pos]
            params = component.setdefault("params", {})
            before = (params.get("port"), params.get("pin"))
            params["port"], params["pin"] = pin
            pin_index.pop(before, None)
            pin_index[pin] = want["id"]
            matched.add(want["id"])
            changes.append(
                {
                    "op": "update",
                    "id": component.get("id"),
                    "detail": f"P{before[0]}{before[1]} → P{want['port']}{want['pin']}",
                }
            )
            continue
        component_id, suffix = want["id"], 2
        while component_id in gpio_pos:
            component_id = f"{want['id']}_{suffix}"
            suffix += 1
        components.append(
            {
                "id": component_id,
                "type": "hal.gpio",
                "params": {"port": want["port"], "pin": want["pin"]},
            }
        )
        gpio_pos[component_id] = len(components) - 1
        pin_index[pin] = component_id
        matched.add(component_id)
        changes.append({"op": "add", "id": component_id, "detail": f"P{want['port']}{want['pin']}"})

    for component_id, pos in gpio_pos.items():
        if component_id in matched:
            continue
        warnings.append(
            {
                "code": E.HARDWARE_DRIFT,
                "path": pointer("components", pos),
                "message": f"组件 {component_id} 在 .ioc 中找不到对应 GPIO_Label（可能已改名或删除）",
                "hint": f"efw rm --id {component_id}，或在 CubeMX 里恢复标签后重试",
                "severity": "warning",
            }
        )

    unmapped: list[str] = []
    index = {item.get("id"): pos for pos, item in enumerate(components)}
    for entry in hardware["peripherals"]:
        want_component = _component_for(entry["id"], entry["kind"], values)
        if want_component is None:
            unmapped.append(entry["id"])
            continue
        pos = index.get(want_component["id"])
        if pos is None:
            components.append(want_component)
            index[want_component["id"]] = len(components) - 1
            changes.append(
                {"op": "add", "id": want_component["id"], "detail": want_component["type"]}
            )
            continue
        existing = components[pos]
        if existing.get("type") != want_component["type"]:
            warnings.append(
                {
                    "code": E.HARDWARE_DRIFT,
                    "path": pointer("components", pos, "type"),
                    "message": f"组件 {want_component['id']} 类型与 .ioc 不一致：工程为 {existing.get('type')}，.ioc 为 {want_component['type']}",
                    "hint": f"efw rm --id {want_component['id']} 后重新同步",
                    "severity": "warning",
                }
            )
            continue
        params = existing.setdefault("params", {})
        if params.get("bus_id") != want_component["params"]["bus_id"]:
            params["bus_id"] = want_component["params"]["bus_id"]
            changes.append(
                {"op": "update", "id": want_component["id"], "detail": f"bus_id={params['bus_id']}"}
            )

    if unmapped:
        warnings.append(
            {
                "code": E.HARDWARE_UNMAPPED,
                "path": "components",
                "message": "catalog 暂无对应类型，未生成组件：" + "、".join(unmapped),
                "hint": "需要时用 efw add --type hal.custom --id <name> 手工建实例",
                "severity": "warning",
            }
        )

    capacity = _capacity(components, Catalog.load(find_efw_root(root)))
    if capacity:
        current = dict(data.get("capacity") or {})
        merged = dict(current)
        merged["hals"] = max(current.get("hals", 0), capacity["hals"])
        if merged != current:
            data["capacity"] = merged
            changes.append(
                {"op": "update", "id": "capacity.hals", "detail": f"hals={merged['hals']}"}
            )

    if changes:
        data["components"] = components
        write_json_atomic(manifest, data)
    return {
        "name": data.get("name", root.name),
        "project": PROJECT_NAME,
        "ioc": ioc.relative_to(root).as_posix(),
        "changes": changes,
        "components": len(components),
        "warnings": warnings,
    }


def detect_drift(root: Path, components: list[dict]) -> list[dict]:
    """比对 .ioc 与工程里的 GPIO 声明；无 .ioc 或解析失败时返回空。

    按物理引脚比对而不是按组件 id：标签改名不影响绑定，只有引脚变化才算漂移。
    """
    ioc = find_ioc(root)
    if ioc is None:
        return []
    try:
        hardware = _parse_hardware(_read_ioc(ioc))
    except (OSError, UnicodeDecodeError):
        return []

    desired = {(item["port"], item["pin"]): item for item in _labeled_pins(hardware)}
    warnings: list[dict] = []
    declared: set[tuple[str, int]] = set()
    for pos, item in enumerate(components):
        if item.get("type") != "hal.gpio":
            continue
        params = item.get("params") or {}
        pin = (params.get("port"), params.get("pin"))
        if pin in desired:
            declared.add(pin)
            continue
        warnings.append(
            issue(
                E.HARDWARE_DRIFT,
                pointer("components", pos, "params", "pin"),
                f"{item.get('id')} 声明的引脚 P{pin[0]}{pin[1]} 在 .ioc 中已不存在",
                "efw import --sync 按 .ioc 更新引脚",
            )
        )
    for pin, want in desired.items():
        if pin in declared:
            continue
        warnings.append(
            issue(
                E.HARDWARE_DRIFT,
                "components",
                f"GPIO 标签 {want['label']}（P{pin[0]}{pin[1]}）已在 .ioc 配置，但工程未声明",
                "efw import --sync",
            )
        )
    return warnings
