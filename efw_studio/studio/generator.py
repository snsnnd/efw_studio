"""生成器：模板渲染、USER CODE 合并、manifest 与 --check。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import STUDIO_VERSION, checker, model, templates
from . import errors as E
from .errors import StudioError, issue
from .ids import symbol_for
from .model import DEFAULT_APP, TARGET_TOOLCHAIN, Project, write_json_atomic

GENERATED_ENTRY = "efw_app_entry.c"
MANIFEST = ".efw-manifest"
ORPHAN = ".efw-orphan"

REGION_BEGIN = re.compile(r"/\*\s*USER CODE BEGIN\s+(EFW_[A-Za-z0-9_]+)\s*\*/")
REGION_END = re.compile(r"/\*\s*USER CODE END\s+(EFW_[A-Za-z0-9_]+)\s*\*/")
USER_PLACEHOLDER = "/*USER*/"

REGISTRY_HEADERS = {
    "hal": "efw/hal/hal.h",
    "comm": "efw/comm/comm.h",
    "sensor": "efw/device/sensor.h",
    "actuator": "efw/device/actuator.h",
    "algorithm": "efw/algorithm/registry.h",
}

SIGNATURES = {
    "hal": {
        "init": "(void *ctx)",
        "read": "(void *ctx, void *buf, uint16_t len, uint16_t *actual)",
        "write": "(void *ctx, const void *buf, uint16_t len, uint16_t *actual)",
        "ioctl": "(void *ctx, uint32_t cmd, void *arg)",
    },
    "comm": {
        "open": "(void *ctx)",
        "close": "(void *ctx)",
        "send": "(void *ctx, const uint8_t *data, uint16_t len, uint16_t *actual)",
        "recv": "(void *ctx, uint8_t *data, uint16_t len, uint16_t *actual)",
    },
    "sensor": {
        "init": "(void *ctx)",
        "read": "(void *ctx, void *out, uint16_t out_size)",
    },
    "actuator": {
        "init": "(void *ctx)",
        "enable": "(void *ctx)",
        "disable": "(void *ctx)",
        "write": "(void *ctx, const void *cmd, uint16_t cmd_size)",
    },
}

# 用户函数签名（按 kind 统一，组件可后续用 emit.natural 覆盖）
NATURAL = {
    "hal": {
        "init": "efw_status_t {fn}(void)",
        "read": "efw_status_t {fn}(uint8_t *buf, uint16_t len, uint16_t *actual)",
        "write": "efw_status_t {fn}(const uint8_t *buf, uint16_t len, uint16_t *actual)",
        "ioctl": "efw_status_t {fn}(uint32_t cmd, void *arg)",
    },
    "comm": {
        "open": "efw_status_t {fn}(void)",
        "close": "efw_status_t {fn}(void)",
        "send": "efw_status_t {fn}(const uint8_t *data, uint16_t len, uint16_t *actual)",
        "recv": "efw_status_t {fn}(uint8_t *data, uint16_t len, uint16_t *actual)",
    },
    "sensor": {
        "init": "efw_status_t {fn}(void)",
        "read": "efw_status_t {fn}(float *values, uint16_t count)",
    },
    "actuator": {
        "init": "efw_status_t {fn}(void)",
        "enable": "efw_status_t {fn}(void)",
        "disable": "efw_status_t {fn}(void)",
        "write": "efw_status_t {fn}(int32_t value)",
    },
}

# 生命周期钩子可省略：生成弱符号默认实现
OPTIONAL = {
    "hal": ("init", "ioctl"),
    "comm": ("open", "close"),
    "sensor": ("init",),
    "actuator": ("init", "enable", "disable"),
}

HANDLE_TYPES = {
    "hal": ("efw_hal_handle_t", "efw_hal_get_handle"),
    "comm": ("efw_comm_handle_t", "efw_comm_get_handle"),
    "sensor": ("efw_sensor_handle_t", "efw_sensor_get_handle"),
    "actuator": ("efw_actuator_handle_t", "efw_actuator_get_handle"),
    "algorithm": ("efw_algo_handle_t", "efw_algo_get_handle"),
}


@dataclass
class GenResult:
    hash: str
    differences: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)


def source_hash(project: Project, catalog) -> str:
    data = project.data
    used = sorted({item.get("type") for item in project.components if item.get("type")})
    payload = {
        "schema": data.get("schema"),
        "efw": data.get("efw"),
        "target": data.get("target"),
        "modules": data.get("modules", {}),
        "capacity": data.get("capacity", {}),
        "sources": data.get("sources"),
        "components": sorted(project.components, key=lambda item: item.get("id", "")),
        "catalog": [catalog.entries[name] for name in used if name in catalog.entries],
        "generator": STUDIO_VERSION,
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _enabled(project: Project, catalog, defaults: dict, key: str) -> bool:
    value = project.data.get("modules", {}).get(key)
    if value is None:
        return bool(defaults.get("EFW_ENABLE_" + key.upper(), 1))
    return bool(value)


def _effective_params(entry: dict, item: dict) -> list[dict]:
    supplied = item.get("params") or {}
    params = []
    for spec in entry.get("params", []):
        if spec.get("scope") != "instance":
            continue
        params.append({"key": spec["key"], "type": spec["type"], "value": supplied.get(spec["key"], spec["default"])})
    return params


def _split_io(reference: str) -> tuple[str, str] | None:
    if not isinstance(reference, str) or ":" not in reference:
        return None
    kind, name = reference.split(":", 1)
    if kind not in ("hal", "comm") or not name:
        return None
    return kind, name


def build_instances(project: Project, catalog) -> list[dict]:
    instances = []
    for item in sorted(project.components, key=lambda entry: entry.get("id", "")):
        component_id = item.get("id", "")
        entry = catalog.entries.get(item.get("type"))
        if entry is None:
            raise StudioError(
                E.UNKNOWN_COMPONENT,
                f"组件类型 {item.get('type')!r} 不在 catalog 中",
                hint="efw catalog list",
            )
        group = entry["kind"]
        emit = entry["emit"]
        callbacks = emit["callbacks"]
        impl = item.get("impl") or {}
        user_functions = {
            slot: impl.get(slot) or f"{component_id}_{slot}" for slot in callbacks
        }
        instance = {
            "id": component_id,
            "entry": entry,
            "kind_group": group,
            "callbacks": callbacks,
            "user_functions": user_functions,
            "data_type": emit.get("data_type"),
            "header": emit["header"],
            "type_const": emit["type_const"],
            "ops_type": emit["ops_type"],
            "register": emit["register"],
            "ops_symbol": emit["ops_symbol"].format(id=symbol_for(component_id)),
            "ctx_symbol": symbol_for(component_id, "ctx"),
            "handle_type": HANDLE_TYPES[group][0],
            "handle_name": f"g_efw_{component_id}_handle",
            "get_handle_call": (
                f"{HANDLE_TYPES[group][1]}(\"{component_id}\", &g_efw_{component_id}_handle)"
            ),
            "params": _effective_params(entry, item),
        }
        if group == "algorithm":
            instance.update(_algorithm_parts(instance))
        else:
            instance.update(_device_parts(instance, item))
        instances.append(instance)
    return instances


def natural_signature(group: str, slot: str, fn: str, data_type: str | None = None) -> str:
    """用户函数的自然签名；组件级 data_type 覆盖 kind 级默认。"""
    if group == "sensor" and slot == "read" and data_type:
        return f"efw_status_t {fn}({data_type} *out)"
    if group == "actuator" and slot == "write" and data_type:
        return f"efw_status_t {fn}(const {data_type} *cmd)"
    return NATURAL[group][slot].format(fn=fn)


def _device_parts(instance: dict, item: dict) -> dict:
    group = instance["kind_group"]
    component_id = instance["id"]
    callbacks = instance["callbacks"]
    user = instance["user_functions"]
    data_type = instance.get("data_type")
    extern_lines: list[str] = []
    defaults: list[str] = []
    adapters: list[str] = []
    callback_map: dict[str, str] = {}
    for slot in callbacks:
        natural = natural_signature(group, slot, user[slot], data_type)
        extern_lines.append(f"extern {natural};")
        if slot in OPTIONAL[group]:
            defaults.append(_weak_text(natural, slot))
        callback = f"{component_id}_{slot}_cb"
        callback_map[slot] = callback
        adapters.append(_adapter_text(group, slot, callback, user[slot], data_type))
    bind_text, bind_call = _bind_block(instance, item)
    return {
        "extern_lines": extern_lines,
        "default_text": "\n\n".join(defaults),
        "adapter_text": "\n\n".join(adapters),
        "callback_map": callback_map,
        "storage_lines": [],
        "ops_text": _device_ops(instance, item, callbacks, callback_map),
        "bind_text": bind_text,
        "bind_call": bind_call,
    }


def _weak_text(natural: str, slot: str) -> str:
    body = "    return EFW_OK;\n"
    if slot == "ioctl":
        body = "    (void)cmd;\n    (void)arg;\n    return EFW_OK;\n"
    return f"EFW_STUDIO_WEAK {natural}\n{{\n{body}}}"


def _adapter_text(group: str, slot: str, callback: str, fn: str, data_type: str | None = None) -> str:
    head = f"static efw_status_t {callback}(void *ctx"
    if group == "hal" and slot == "read":
        return (
            head + ", void *buf, uint16_t len, uint16_t *actual)\n{\n"
            "    (void)ctx;\n"
            f"    return {fn}((uint8_t *)buf, len, actual);\n}}"
        )
    if group == "hal" and slot == "write":
        return (
            head + ", const void *buf, uint16_t len, uint16_t *actual)\n{\n"
            "    (void)ctx;\n"
            f"    return {fn}((const uint8_t *)buf, len, actual);\n}}"
        )
    if group == "hal" and slot == "ioctl":
        return (
            head + ", uint32_t cmd, void *arg)\n{\n"
            "    (void)ctx;\n"
            f"    return {fn}(cmd, arg);\n}}"
        )
    if group == "comm" and slot in ("send", "recv"):
        const = "const " if slot == "send" else ""
        return (
            head + f", {const}uint8_t *data, uint16_t len, uint16_t *actual)\n{{\n"
            "    (void)ctx;\n"
            f"    return {fn}(data, len, actual);\n}}"
        )
    if group == "sensor" and slot == "read":
        if data_type:
            return (
                head + ", void *out, uint16_t out_size)\n{\n"
                "    (void)ctx;\n"
                f"    if (out == NULL || out_size < sizeof({data_type})) {{\n        return EFW_ERR_INVALID;\n    }}\n"
                f"    return {fn}(({data_type} *)out);\n}}"
            )
        return (
            head + ", void *out, uint16_t out_size)\n{\n"
            "    (void)ctx;\n"
            "    if (out == NULL) {\n        return EFW_ERR_INVALID;\n    }\n"
            f"    return {fn}((float *)out, (uint16_t)(out_size / sizeof(float)));\n}}"
        )
    if group == "actuator" and slot == "write":
        if data_type:
            return (
                head + ", const void *cmd, uint16_t cmd_size)\n{\n"
                "    (void)ctx;\n"
                f"    if (cmd == NULL || cmd_size < sizeof({data_type})) {{\n        return EFW_ERR_INVALID;\n    }}\n"
                f"    return {fn}((const {data_type} *)cmd);\n}}"
            )
        return (
            head + ", const void *cmd, uint16_t cmd_size)\n{\n"
            "    int32_t value;\n"
            "    (void)ctx;\n"
            "    if (cmd == NULL || cmd_size < sizeof(value)) {\n        return EFW_ERR_INVALID;\n    }\n"
            "    memcpy(&value, cmd, sizeof(value));\n"
            f"    return {fn}(value);\n}}"
        )
    # init / open / close / enable / disable：忽略 ctx
    return head + ")\n{\n    (void)ctx;\n" + f"    return {fn}();\n}}"


def _device_ops(instance: dict, item: dict, callbacks, callback_map: dict[str, str]) -> str:
    group = instance["kind_group"]
    component_id = instance["id"]
    call = callback_map

    if group == "hal":
        base = (
            "    .base = {\n"
            f'        .name = "{component_id}",\n'
            "        .kind = EFW_IO_KIND_HAL,\n"
            "    },\n"
            f"    .type = {instance['type_const']},\n"
            f"    .bus_id = {_param_value(instance, 'bus_id', 0)}u,\n"
        )
        fields = "".join(f"    .{name} = {call[name]},\n" for name in callbacks)
        return (
            f"static {instance['ops_type']} {instance['ops_symbol']} = {{\n"
            + base
            + fields
            + "};\n"
        )

    if group == "comm":
        base = (
            "    .base = {\n"
            f'        .name = "{component_id}",\n'
            "        .kind = EFW_IO_KIND_COMM,\n"
            "    },\n"
            f"    .type = {instance['type_const']},\n"
            f"    .open = {call['open']},\n"
            f"    .close = {call['close']},\n"
            f"    .send = {call['send']},\n"
            f"    .recv = {call['recv']},\n"
        )
        return f"static {instance['ops_type']} {instance['ops_symbol']} = {{\n" + base + "};\n"

    if group == "actuator":
        base = (
            "    .base = {\n"
            f'        .name = "{component_id}",\n'
            "        .kind = EFW_DEVICE_KIND_ACTUATOR,\n"
            "        .io = 0u,\n"
            "        .extra_io_count = 0u,\n"
            "        .extra_io = { 0u },\n"
            f"        .init = {call['init']},\n"
            "    },\n"
            f"    .type = {instance['type_const']},\n"
            f"    .enable = {call['enable']},\n"
            f"    .disable = {call['disable']},\n"
            f"    .write = {call['write']},\n"
        )
        return f"static {instance['ops_type']} {instance['ops_symbol']} = {{\n" + base + "};\n"

    channel_count = _param_value(instance, "channel_count", 1)
    base = (
        "    .base = {\n"
        f'        .name = "{component_id}",\n'
        "        .kind = EFW_DEVICE_KIND_SENSOR,\n"
        "        .io = 0u,\n"
        "        .extra_io_count = 0u,\n"
        "        .extra_io = { 0u },\n"
        f"        .init = {call['init']},\n"
        "    },\n"
        f"    .type = {instance['type_const']},\n"
        f"    .channel_count = {int(channel_count)}u,\n"
        f"    .read = {call['read']},\n"
    )
    return f"static {instance['ops_type']} {instance['ops_symbol']} = {{\n" + base + "};\n"


def _param_value(instance: dict, key: str, fallback):
    for param in instance["params"]:
        if param["key"] == key:
            return param["value"]
    return fallback


def _bind_block(instance: dict, item: dict) -> tuple[str, str | None]:
    component_id = instance["id"]
    ops = instance["ops_symbol"]
    io = item.get("io") or {}
    main = io.get("main")
    extra = io.get("extra") or []
    is_comm = instance["kind_group"] == "comm"
    if instance["kind_group"] == "hal":
        main = None
        extra = []

    used = []
    if main and not is_comm:
        parts = _split_io(main)
        if parts:
            used.append(parts[0])
    for reference in extra:
        parts = _split_io(reference)
        if parts:
            used.append(parts[0])

    lines = [f"static efw_status_t {component_id}_bind_io(void)", "{"]
    if (main and not is_comm) or extra:
        lines.append("    efw_status_t status;")
    for kind in sorted(set(used)):
        lines.append(f"    efw_{kind}_handle_t {kind}_handle;")
    lines.append("")
    # ctx 是运行期符号（extern void *<id>_ctx），不能出现在静态初始化器里
    lines.append(f"    {ops}.base.ctx = {symbol_for(component_id, 'ctx')};")

    if main:
        kind, name = _split_io(main)
        if is_comm:
            lines.append(f'    {ops}.hal_name = "{name}";')
        else:
            lines.append(f'    status = efw_{kind}_get_handle("{name}", &{kind}_handle);')
            lines.append("    if (status != EFW_OK) {\n        return status;\n    }")
            lines.append(f"    {ops}.base.io = efw_io_handle_from_{kind}({kind}_handle);")

    if extra:
        for position, reference in enumerate(extra):
            kind, name = _split_io(reference)
            lines.append(f'    status = efw_{kind}_get_handle("{name}", &{kind}_handle);')
            lines.append("    if (status != EFW_OK) {\n        return status;\n    }")
            lines.append(f"    {ops}.base.extra_io[{position}] = efw_io_handle_from_{kind}({kind}_handle);")
        lines.append(f"    {ops}.base.extra_io_count = {len(extra)}u;")

    lines.append("\n    return EFW_OK;\n}")
    return "\n".join(lines), f"{component_id}_bind_io"


def _algorithm_parts(instance: dict) -> dict:
    entry = instance["entry"]
    emit = entry["emit"]
    ctx_type = emit["ctx_type"]
    params = instance["params"]
    storage = []

    buffer_spec = emit.get("ctx_buffer")
    if buffer_spec:
        size = int(_param_value(instance, buffer_spec["size_param"], 1))
        size = max(1, size)
        storage.append(f"static {buffer_spec['c_type']} {instance['id']}_buffer[{size}];")

    initializers = []
    for param in params:
        initializers.append(f"    .{param['key']} = {templates.c_value(param)},")
    if buffer_spec:
        initializers.append(f"    .{buffer_spec['field']} = {instance['id']}_buffer,")

    if initializers:
        storage.append(
            f"static {ctx_type} {instance['ctx_symbol']} = {{\n" + "\n".join(initializers) + "\n};"
        )
    else:
        storage.append(f"static {ctx_type} {instance['ctx_symbol']};")

    run_symbol = ctx_type[:-2] + "_run" if ctx_type.endswith("_t") else ctx_type + "_run"
    ops = (
        f"static {instance['ops_type']} {instance['ops_symbol']} = {{\n"
        "    .base = {\n"
        f'        .name = "{instance["id"]}",\n'
        "        .kind = EFW_COMPUTE_KIND_ALGORITHM,\n"
        f"        .ctx = &{instance['ctx_symbol']},\n"
        f"        .run = {run_symbol},\n"
        "    },\n"
        f"    .type = {instance['type_const']},\n"
        "};\n"
    )
    return {
        "storage_lines": storage,
        "ops_text": ops,
        "extern_lines": [],
        "default_text": "",
        "adapter_text": "",
        "bind_text": "",
        "bind_call": None,
    }


def _config_defines(project: Project, catalog) -> list[str]:
    defaults = catalog.config_defaults()
    lines = []
    for key, value in project.data.get("modules", {}).items():
        macro = "EFW_ENABLE_" + key.upper()
        if defaults.get(macro) != (1 if value else 0):
            lines.append(f"#define {macro} {1 if value else 0}")
    for key, value in project.data.get("capacity", {}).items():
        macro = "EFW_MAX_" + key.upper()
        if defaults.get(macro) != int(value):
            lines.append(f"#define {macro} {int(value)}")
    return sorted(lines)


def render(project: Project, catalog) -> tuple[dict[str, str], list[dict], str, list[tuple[str, str, str]]]:
    """渲染全部生成文件（相对 generated_dir），返回 (文件表, warnings, hash, orphans)。"""
    digest = source_hash(project, catalog)
    short = digest[:8]
    efw_version = catalog.version
    header = templates.file_header(short, efw_version)
    instances = build_instances(project, catalog)
    warnings: list[dict] = []

    defaults = catalog.config_defaults()
    generated = {
        "efw_user_config.h": templates.user_config(_config_defines(project, catalog), short, efw_version),
        "efw_generated.h": templates.generated_header(
            [
                {"kind": item["kind_group"], "handle_type": item["handle_type"], "handle_name": item["handle_name"]}
                for item in instances
            ],
            short,
            efw_version,
        ),
        "efw_generated.c": templates.generated_source(header, instances, efw_version),
        "efw_app_entry.h": templates.app_entry_header(short, efw_version),
    }

    runtime = _enabled(project, catalog, defaults, "module") and _enabled(project, catalog, defaults, "scheduler")
    modules = {key: _enabled(project, catalog, defaults, key) for key in REGISTRY_HEADERS}
    registry_headers = [REGISTRY_HEADERS[key] for key, enabled in modules.items() if enabled]
    cross = _cross_config(project)
    if cross and _uses_generated_platform(project):
        platform_init, platform_header = "efw_platform_bare_init", "efw_target_platform.h"
    else:
        platform_init, platform_header = project.platform_init, project.platform_header
    template_text = templates.app_entry_source(
        short,
        efw_version,
        runtime,
        modules,
        registry_headers,
        platform_init=platform_init,
        platform_header=platform_header,
    )

    entry_path = project.generated_dir() / GENERATED_ENTRY
    orphans: list[tuple[str, str, str]] = []
    if entry_path.is_file():
        regions = extract_regions(entry_path.read_text(encoding="utf-8"), entry_path.name)
        template_text, dropped = merge_regions(template_text, regions)
        for name in dropped:
            warnings.append(
                issue(E.USER_REGION_DROPPED, None, f"{entry_path.name} 的区 {name} 已不在模板中，内容写入 {ORPHAN}")
            )
            orphans.append((entry_path.name, name, regions[name]))
    generated[GENERATED_ENTRY] = template_text

    if cross:
        target = project.data.get("target") or {}
        generated["startup.c"] = templates.target_startup(short, efw_version)
        generated["linker.ld"] = templates.target_linker(
            short, efw_version, int(target.get("flash_kb", 0)), int(target.get("ram_kb", 0))
        )
        generated["efw_target_platform.h"] = templates.target_platform_header(short, efw_version)
        generated["efw_target_platform.c"] = templates.target_platform_source(short, efw_version)

    generated["CMakeLists.txt"] = templates.cmake_lists(
        _cmake_sources(project, instances, cross), _cmake_includes(project, catalog), cross
    )
    return generated, warnings, digest, orphans


def _cross_config(project: Project) -> dict | None:
    if project.toolchain != TARGET_TOOLCHAIN:
        return None
    return {"core": project.data.get("target", {}).get("core", "cortex-m3"), "linker": "linker.ld"}


def _uses_generated_platform(project: Project) -> bool:
    """工程没有自己的板级平台代码时，才由生成物提供 SysTick 与 bare_init。"""
    if project.toolchain != TARGET_TOOLCHAIN:
        return False
    return project.sources.get("platform_init") in (None, "", model.DEFAULT_PLATFORM_INIT)


def _rel(target: Path, base: Path) -> str:
    return model.relative_posix(target, base)


def _impl_path(project: Project, item: dict) -> Path:
    impl = item.get("impl") or {}
    return project.root / impl.get("file", f"Core/Src/{item['id']}_impl.c")


def _source_paths(project: Project, instances: list[dict], cross: dict | None, platform: bool = True) -> list[Path]:
    generated = project.generated_dir()
    paths = [generated / "efw_generated.c", generated / "efw_app_entry.c"]
    paths.append(_efw_root(project) / "src" / "efw_all.c")
    if platform:
        if cross:
            paths.append(generated / "efw_target_platform.c")
            paths.append(generated / "startup.c")
        else:
            paths.append(_efw_root(project) / "src" / "platform" / "host.c")
    else:
        paths.append(generated / "efw_runtime.c")
        if _uses_generated_platform(project):
            paths.append(generated / "efw_target_platform.c")
    paths.append(project.app_path())
    by_id = {item.get("id"): item for item in project.components}
    for instance in sorted(instances, key=lambda item: item["id"]):
        if instance["kind_group"] in ("hal", "comm", "sensor", "actuator"):
            paths.append(_impl_path(project, by_id[instance["id"]]))
    return paths


def _cmake_sources(project: Project, instances: list[dict], cross: dict | None = None) -> list[str]:
    generated = project.generated_dir()
    return [_rel(path, generated) for path in _source_paths(project, instances, cross)]


def keil_manifest(project: Project, catalog) -> dict:
    """Keil 集成清单：只描述需要加入工程的文件与选项，不触碰 .uvprojx。"""
    instances = build_instances(project, catalog)
    root = project.root
    sources = [_rel(path, root) for path in _source_paths(project, instances, None, platform=False)]
    includes = [
        _rel(project.generated_dir(), root),
        _rel(catalog.efw_root / "include", root),
        _rel(catalog.efw_root / "src", root),
    ]
    for extra in project.sources.get("include_dirs", []) or []:
        if isinstance(extra, str) and extra and extra not in includes:
            includes.append(extra)
    notes = [
        "不要加入 efw/src/platform/host.c：它是宿主实现，Keil 工程应使用板级平台代码",
        f"生命周期入口调用 {project.platform_init}()，需要工程提供该符号；"
        "可用 sources.platform_init / sources.platform_header 指向板级实现",
        "先运行 efw gen，确保清单内的生成文件已存在",
        "本命令只输出清单，不会修改 .uvprojx",
    ]
    if project.toolchain == TARGET_TOOLCHAIN:
        notes.append(
            "当前 toolchain=arm-none-eabi：linker.ld 与 CMakeLists.txt 只适用于 GNU 工具链，"
            "Keil 请使用自己的启动文件与分散加载文件"
        )
    return {
        "sources": sources,
        "include_dirs": includes,
        "defines": ["EFW_USER_CONFIG=<efw_user_config.h>"],
        "options": ["-std=c11（AC6）", "--c99（AC5，且不支持 C11 运行库）"],
        "notes": notes,
        "platform_init": project.platform_init,
        "platform_header": project.platform_header,
    }


def _cmake_includes(project: Project, catalog) -> list[str]:
    generated = project.generated_dir()
    includes = [
        "${CMAKE_CURRENT_SOURCE_DIR}",
        "${CMAKE_CURRENT_SOURCE_DIR}/" + _rel(catalog.efw_root / "include", generated),
        "${CMAKE_CURRENT_SOURCE_DIR}/" + _rel(catalog.efw_root / "src", generated),
    ]
    for extra in project.sources.get("include_dirs", []) or []:
        includes.append("${CMAKE_CURRENT_SOURCE_DIR}/" + _rel(project.root / extra, generated))
    return includes


def _efw_root(project: Project) -> Path:
    raw = project.data.get("efw", {}).get("path", "")
    path = Path(raw)
    return path if path.is_absolute() else (project.root / path)


def extract_regions(text: str, filename: str) -> dict[str, str]:
    regions: dict[str, str] = {}
    current = None
    start_line = 0
    buffer: list[str] = []
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        begin = REGION_BEGIN.search(line)
        end = REGION_END.search(line)
        if begin and end:
            raise _broken(filename, number, "开始与结束标记在同一行")
        if begin:
            if current is not None:
                raise _broken(filename, number, f"区 {current} 未结束就出现新区 {begin.group(1)}")
            current = begin.group(1)
            start_line = number
            buffer = []
        elif end:
            if current is None:
                raise _broken(filename, number, f"结束标记 {end.group(1)} 没有对应的开始标记")
            if end.group(1) != current:
                raise _broken(filename, number, f"区名不匹配：{current} vs {end.group(1)}")
            if current in regions:
                raise _broken(filename, number, f"区 {current} 重复出现")
            regions[current] = "\n".join(buffer)
            current = None
        elif current is not None:
            buffer.append(line)
    if current is not None:
        raise _broken(filename, start_line, f"区 {current} 缺少结束标记")
    return regions


def _broken(filename: str, line: int, detail: str) -> StudioError:
    return StudioError(
        E.USER_REGION_BROKEN,
        f"{filename}:{line} USER CODE 区标记不完整：{detail}",
        path=filename,
        hint="修正 /* USER CODE BEGIN EFW_X */ 与 END 的配对后重试",
    )


def merge_regions(template: str, regions: dict[str, str]) -> tuple[str, list[str]]:
    lines = template.replace("\r\n", "\n").split("\n")
    output: list[str] = []
    used: set[str] = set()
    index = 0
    while index < len(lines):
        line = lines[index]
        output.append(line)
        begin = REGION_BEGIN.search(line)
        if begin:
            name = begin.group(1)
            used.add(name)
            content = regions.get(name, "")
            if content:
                output.extend(content.split("\n"))
            index += 1
            while index < len(lines) and not REGION_END.search(lines[index]):
                index += 1
            if index < len(lines):
                output.append(lines[index])
        index += 1
    dropped = [name for name in regions if name not in used]
    return "\n".join(output), dropped


def strip_regions(text: str) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    output: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        output.append(line)
        if REGION_BEGIN.search(line):
            index += 1
            while index < len(lines) and not REGION_END.search(lines[index]):
                index += 1
            if index < len(lines):
                output.append(USER_PLACEHOLDER)
                output.append(lines[index])
        index += 1
    return "\n".join(output)


def _normalized(text: str, has_regions: bool) -> str:
    text = text.replace("\r\n", "\n")
    return strip_regions(text) if has_regions else text


def _append_orphan(project: Project, filename: str, region: str, content: str) -> None:
    path = project.generated_dir() / ORPHAN
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = f"\n/* ---- {filename} : {region} ---- */\n{content}\n"
    previous = path.read_text(encoding="utf-8") if path.is_file() else ""
    _write_text(path, previous + entry)


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".efw.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _manifest_files(project: Project) -> set[str]:
    path = project.generated_dir() / MANIFEST
    if not path.is_file():
        return set()
    try:
        return set(json.loads(path.read_text(encoding="utf-8")).get("files", []))
    except (json.JSONDecodeError, OSError):
        return set()


def generate(project: Project, catalog, check: bool = False, dry_run: bool = False) -> GenResult:
    errors, _ = checker.validate(project, catalog)
    if errors:
        raise E.ValidationFailed(errors)

    files, warnings, digest, orphans = render(project, catalog)
    generated = project.generated_dir()
    result = GenResult(hash=digest, warnings=warnings)

    for name in sorted(files):
        target = generated / name
        has_regions = name == GENERATED_ENTRY
        if not target.is_file():
            result.differences.append(name)
            continue
        current = _normalized(target.read_text(encoding="utf-8"), has_regions)
        if current != _normalized(files[name], has_regions):
            result.differences.append(name)

    if check:
        return result

    previous = _manifest_files(project)
    planned = set(files) | {MANIFEST}
    result.removed = sorted(previous - set(files))

    if dry_run:
        result.written = sorted(files)
        result.created = [str(path.relative_to(project.root).as_posix()) for path in _missing_user_files(project)]
        return result

    for name in sorted(files):
        _write_text(generated / name, files[name])
        result.written.append(name)

    for name in result.removed:
        target = generated / name
        if target.is_file():
            target.unlink()

    for path in _missing_user_files(project, catalog):
        _write_text(path, _user_file_content(project, catalog, path))
        result.created.append(path.relative_to(project.root).as_posix())

    for filename, region, content in orphans:
        _append_orphan(project, filename, region, content)

    write_json_atomic(generated / MANIFEST, {"schema": 1, "files": sorted(files)})
    return result


def _missing_user_files(project: Project, catalog=None) -> list[Path]:
    missing = []
    app = project.app_path()
    if not project.in_place and not app.is_file():
        missing.append(app)
    for item in sorted(project.components, key=lambda entry: entry.get("id", "")):
        if catalog is not None:
            entry = catalog.entries.get(item.get("type"))
            group = entry["kind"] if entry else ""
        else:
            group = item.get("type", "").split(".", 1)[0]
        if group in ("hal", "comm", "sensor", "actuator"):
            path = _impl_path(project, item)
            if not path.is_file():
                missing.append(path)
    return missing


def _user_file_content(project: Project, catalog, path: Path) -> str:
    short = source_hash(project, catalog)[:8]
    if path == project.app_path():
        return templates.main_source(short, catalog.version)
    for item in project.components:
        if _impl_path(project, item) == path:
            entry = catalog.entries[item["type"]]
            group = entry["kind"]
            callbacks = entry["emit"]["callbacks"]
            impl = item.get("impl") or {}
            data_type = entry["emit"].get("data_type")
            signatures = {
                slot: natural_signature(group, slot, impl.get(slot) or f"{item['id']}_{slot}", data_type)
                for slot in callbacks
            }
            required = tuple(slot for slot in callbacks if slot not in OPTIONAL.get(group, ()))
            optional = tuple(slot for slot in callbacks if slot in OPTIONAL.get(group, ()))
            return templates.impl_source(group, item["id"], entry, signatures, required, optional)
    return ""


def apply_generated(project: Project, catalog) -> GenResult:
    """供 CLI 使用：渲染并写入，同时回报与磁盘的差异。"""
    return generate(project, catalog)
