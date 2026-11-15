"""三层校验：结构 → 引用 → 语义，外加提示层。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import errors as E
from . import model
from .errors import issue, pointer
from .ids import is_valid_c_identifier, is_valid_id

CORES = ("cortex-m3", "cortex-m4", "cortex-m7")
CAPACITY_KEYS = {
    "sensor": ("sensors", "EFW_MAX_SENSORS"),
    "actuator": ("actuators", "EFW_MAX_ACTUATORS"),
    "algorithm": ("algos", "EFW_MAX_ALGOS"),
    "hal": ("hals", "EFW_MAX_HALS"),
    "comm": ("comms", "EFW_MAX_COMMS"),
    "module": ("modules", "EFW_MAX_MODULES"),
    "state_machine": ("state_machines", "EFW_MAX_STATE_MACHINES"),
}


def module_switch(key: str) -> str:
    return "EFW_ENABLE_" + key.upper()


def module_value(data: dict, defaults: dict, key: str) -> bool:
    value = data.get("modules", {}).get(key)
    if value is None:
        return bool(defaults.get(module_switch(key), 1))
    return bool(value)


def capacity_value(data: dict, defaults: dict, key: str, macro: str) -> int:
    value = data.get("capacity", {}).get(key)
    if value is None:
        return int(defaults.get(macro, 0))
    return int(value)


def validate(project: model.Project, catalog) -> tuple[list[dict], list[dict]]:
    data = project.data
    errors = model.validate_structure(data)
    if errors:
        return E.sort_issues(errors), []

    defaults = catalog.config_defaults()
    warnings: list[dict] = []
    components = data.get("components", [])

    core = data["target"].get("core", "")
    if core not in CORES:
        errors.append(
            issue(
                E.TARGET_UNSUPPORTED,
                None,
                f"内核 {core!r} 低于 ARMv7-M，库无法提供无锁原子操作",
                "改用 cortex-m3 / cortex-m4 / cortex-m7",
            )
        )

    by_id = {item.get("id"): item for item in components if isinstance(item, dict)}
    kind_counts: dict[str, int] = {}

    for index, item in enumerate(components):
        base = pointer("components", index)
        type_id = item["type"]
        entry = catalog.entries.get(type_id)
        if entry is None:
            errors.append(
                issue(
                    E.UNKNOWN_COMPONENT,
                    base + pointer("type"),
                    f"组件类型 {type_id!r} 不在 catalog 中",
                    "efw catalog list",
                )
            )
            continue

        kind = entry["kind"]
        kind_counts[kind] = kind_counts.get(kind, 0) + 1

        _check_modules(item, index, entry, data, defaults, errors)
        _check_requires(item, index, entry, by_id, errors)
        _check_io(item, index, entry, catalog, by_id, defaults, errors)
        _check_params(item, index, entry, errors, warnings)
        _check_impl(project, item, index, warnings)

    _check_impl_names(components, catalog, errors)
    _check_paths(project, components, catalog, errors)
    _check_resources(components, catalog, errors)

    for kind, (key, macro) in CAPACITY_KEYS.items():
        count = kind_counts.get(kind, 0)
        limit = capacity_value(data, defaults, key, macro)
        if count > limit:
            errors.append(
                issue(
                    E.CAPACITY_EXCEEDED,
                    pointer("capacity", key),
                    f"{kind} 实例 {count} 个，超过 capacity.{key}={limit}",
                    f"efw set --capacity {key}={count}",
                )
            )

    app = project.sources.get("app", model.DEFAULT_APP)
    if _is_project_relative(app) and not (project.root / app).is_file():
        warnings.append(
            issue(
                E.SOURCE_MISSING,
                pointer("sources", "app"),
                f"应用入口尚未创建：{app}",
                "efw gen 会生成骨架",
            )
        )

    warnings.extend(_generated_extras(project))
    warnings.extend(_hardware_drift(project, components))

    return E.sort_issues(errors), E.sort_issues(warnings)


def _hardware_drift(project: model.Project, components: list[dict]) -> list[dict]:
    """工程内有 .ioc 时，检查引脚声明是否与 CubeMX 一致（提示层，不阻断）。"""
    from . import importer

    return importer.detect_drift(project.root, components)


def _check_modules(item, index, entry, data, defaults, errors) -> None:
    for key in entry.get("requires", {}).get("modules", []):
        if not module_value(data, defaults, key):
            errors.append(
                issue(
                    E.MODULE_DISABLED,
                    pointer("components", index, "type"),
                    f"{entry['id']} 需要模块 {key}，当前为关闭",
                    f"efw set --module {key}=1",
                )
            )


def _check_requires(item, index, entry, by_id, errors) -> None:
    for required in entry.get("requires", {}).get("components", []):
        if required not in by_id and required not in {other.get("type") for other in by_id.values()}:
            errors.append(
                issue(
                    E.UNKNOWN_COMPONENT,
                    pointer("components", index, "type"),
                    f"{entry['id']} 依赖组件 {required}，工程中不存在",
                    f"efw add --type {required} --id <name>",
                )
            )


def _split_io(reference: str) -> tuple[str, str] | None:
    if not isinstance(reference, str) or ":" not in reference:
        return None
    kind, name = reference.split(":", 1)
    if kind not in ("hal", "comm") or not name:
        return None
    return kind, name


def _check_io(item, index, entry, catalog, by_id, defaults, errors) -> None:
    io = item.get("io")
    spec = entry.get("io")
    base = pointer("components", index, "io")

    if spec is None:
        if io:
            errors.append(
                issue(E.UNKNOWN_IO, base, f"{entry['id']} 不接受 IO 绑定", "从工程里删除该实例的 io 字段")
            )
        return

    if io is None:
        io = {}

    main_spec = spec.get("main")
    main = io.get("main")
    if main_spec:
        if not main:
            if main_spec.get("required"):
                errors.append(
                    issue(
                        E.IO_REQUIRED,
                        base + pointer("main"),
                        f"{entry['id']} 需要主 IO（{'/'.join(main_spec.get('roles', []))}）",
                        f"efw bind --id {item['id']} --main hal:<name>",
                    )
                )
        else:
            _check_io_ref(main, base + pointer("main"), main_spec, by_id, errors)

    extra_specs = spec.get("extra", [])
    extra = io.get("extra") or []
    limit = min(len(extra_specs), int(defaults.get("EFW_MAX_DEVICE_EXTRA_IO", len(extra_specs))))
    if len(extra) > limit:
        errors.append(
            issue(
                E.TOO_MANY_EXTRA,
                base + pointer("extra"),
                f"{entry['id']} 最多 {limit} 个附加 IO，实际 {len(extra)} 个",
                f"efw bind --id {item['id']} --extra <hal:name>",
            )
        )
    for position, reference in enumerate(extra[:limit]):
        spec_item = extra_specs[position]
        _check_io_ref(reference, base + pointer("extra", position), spec_item, by_id, errors)
    for position, spec_item in enumerate(extra_specs):
        if spec_item.get("required") and position >= len(extra):
            errors.append(
                issue(
                    E.IO_REQUIRED,
                    base + pointer("extra", position),
                    f"{entry['id']} 缺少附加 IO {spec_item.get('name')}",
                    f"efw bind --id {item['id']} --extra hal:<name>",
                )
            )


def _check_io_ref(reference, path, spec_item, by_id, errors) -> None:
    parts = _split_io(reference)
    if parts is None:
        errors.append(issue(E.UNKNOWN_IO, path, f"IO 引用 {reference!r} 格式应为 hal:<name> 或 comm:<name>"))
        return
    kind, name = parts
    if kind not in spec_item.get("roles", []):
        errors.append(
            issue(
                E.UNKNOWN_IO,
                path,
                f"IO {reference!r} 的类型 {kind} 不在允许范围 {'/'.join(spec_item.get('roles', []))}",
            )
        )
        return
    target = by_id.get(name)
    if target is None:
        errors.append(issue(E.UNKNOWN_IO, path, f"IO 引用的实例 {name!r} 不存在", "efw add --type hal.adc --id " + name))
    elif target.get("type", "").split(".", 1)[0] != kind:
        errors.append(issue(E.UNKNOWN_IO, path, f"实例 {name!r} 的类型不是 {kind}"))


def _check_params(item, index, entry, errors, warnings) -> None:
    params = item.get("params") or {}
    instance_specs = catalog_instance_params(entry)
    config_keys = {param["key"] for param in entry.get("params", []) if param.get("scope") == "config"}

    for key, value in params.items():
        path = pointer("components", index, "params", key)
        if key in config_keys:
            errors.append(
                issue(
                    E.SCOPE_MISMATCH,
                    path,
                    f"{key} 是编译期参数，不能写在实例 params 中",
                    "efw set --module/--capacity（v1 编译期参数取 library 默认值）",
                )
            )
            continue
        spec = instance_specs.get(key)
        if spec is None:
            errors.append(
                issue(E.UNKNOWN_PARAM, path, f"{entry['id']} 未声明参数 {key!r}", f"efw catalog show {entry['id']}")
            )
            continue
        if not _type_ok(spec["type"], value):
            errors.append(issue(E.PARAM_TYPE, path, f"{key} 需要 {spec['type']}，实际是 {type(value).__name__}"))
            continue
        if _out_of_range(spec, value):
            errors.append(
                issue(
                    E.PARAM_RANGE,
                    path,
                    f"{key}={value!r} 超出范围 {spec.get('min', '-inf')}..{spec.get('max', '+inf')}",
                )
            )
            continue
        if value == spec.get("default") and spec.get("warn_default", True):
            warnings.append(issue(E.PARAM_IS_DEFAULT, path, f"{key} 等于默认值 {spec.get('default')!r}"))


def catalog_instance_params(entry: dict) -> dict:
    return {
        param["key"]: param
        for param in entry.get("params", [])
        if param.get("scope") == "instance"
    }


def _type_ok(kind: str, value) -> bool:
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "bool":
        return isinstance(value, bool)
    if kind in ("string", "enum"):
        return isinstance(value, str)
    return False


def _out_of_range(spec: dict, value) -> bool:
    if spec.get("enum") is not None and value not in spec["enum"]:
        return True
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    if "min" in spec and value < spec["min"]:
        return True
    if "max" in spec and value > spec["max"]:
        return True
    return False


def _is_project_relative(value) -> bool:
    """工程内相对路径：非空字符串、无盘符/根、无 ..。"""
    if not isinstance(value, str) or not value:
        return False
    path = Path(value)
    return not path.is_absolute() and not path.anchor and ".." not in path.parts


def _path_key(value: str) -> str:
    return os.path.normcase(Path(value).as_posix())


def _check_paths(project: model.Project, components: list, catalog, errors: list[dict]) -> None:
    """校验工程内路径合法，且 app 与各 impl.file 不重复。"""
    sources = project.sources
    for key in ("platform_init", "platform_header"):
        value = sources.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(
                issue(E.SCHEMA_INVALID, pointer("sources", key), f"sources.{key} 必须是非空字符串")
            )
    for key in ("app", "generated_dir"):
        value = sources.get(key)
        if value is not None and not _is_project_relative(value):
            errors.append(
                issue(
                    E.PATH_INVALID,
                    pointer("sources", key),
                    f"sources.{key} 必须是工程内的相对路径：{value!r}",
                    "不要使用绝对路径、盘符或 ..",
                )
            )

    seen: dict[str, str] = {}
    app = sources.get("app", model.DEFAULT_APP)
    if _is_project_relative(app):
        seen[_path_key(app)] = "/sources/app"

    for index, item in enumerate(components):
        entry = catalog.entries.get(item.get("type"))
        if entry is None or entry["kind"] not in ("hal", "comm", "sensor", "actuator"):
            continue
        impl = item.get("impl") or {}
        file_name = impl.get("file")
        location = pointer("components", index, "impl", "file")
        if file_name is None:
            file_name = f"Core/Src/{item.get('id')}_impl.c"
        elif not isinstance(file_name, str) or not file_name:
            continue
        elif not _is_project_relative(file_name):
            errors.append(
                issue(
                    E.PATH_INVALID,
                    location,
                    f"impl.file 必须是工程内的相对路径：{file_name!r}",
                    "不要使用绝对路径、盘符或 ..",
                )
            )
            continue
        key = _path_key(file_name)
        if key in seen:
            errors.append(
                issue(
                    E.PATH_DUPLICATE,
                    location,
                    f"实现文件 {file_name} 与 {seen[key]} 冲突",
                    "每个组件使用独立的 impl.file",
                )
            )
        else:
            seen[key] = f"/components/{index}/impl/file"


def _check_resources(components: list, catalog, errors: list[dict]) -> None:
    """同一物理资源只能声明一次：UART3、TIM2、PA12 各算一份资源。

    资源键统一转大写是有意约定：``PA12`` 与 ``pa12`` 视为同一引脚。
    若将来引入大小写敏感的资源标识，需要先改这里。
    """
    claimed: dict[str, str] = {}
    for index, item in enumerate(components):
        entry = catalog.entries.get(item.get("type"))
        if entry is None:
            continue
        params = item.get("params") or {}
        for spec in entry.get("resources", []):
            keys = spec.get("from") or []
            values = [params.get(key) for key in keys]
            if not keys or any(
                isinstance(value, bool) or not isinstance(value, (int, str))
                for value in values
            ):
                continue
            resource = spec["kind"] + ":" + ":".join(str(value).upper() for value in values)
            owner = claimed.get(resource)
            if owner is None:
                claimed[resource] = item.get("id", "?")
                continue
            label = resource.split(":", 1)[1]
            errors.append(
                issue(
                    E.RESOURCE_CONFLICT,
                    pointer("components", index, "params"),
                    f"{spec['kind']} {label} 已被 {owner} 占用",
                    f"给 {item.get('id')} 换一个 {keys[0]}，或删除其中一个实例",
                )
            )


def _check_impl(project: model.Project, item: dict, index: int, warnings) -> None:
    impl = item.get("impl") or {}
    file_name = impl.get("file")
    if _is_project_relative(file_name) and not (project.root / file_name).is_file():
        warnings.append(
            issue(
                E.SOURCE_MISSING,
                pointer("components", index, "impl", "file"),
                f"实现文件尚未创建：{file_name}",
                "efw gen 会按模板创建",
            )
        )


def _check_impl_names(components: list, catalog, errors: list[dict]) -> None:
    """校验 impl.<slot> 的函数名映射：槽位存在、标识符合法、全工程唯一。"""
    seen: dict[str, str] = {}
    for index, item in enumerate(components):
        entry = catalog.entries.get(item.get("type"))
        if entry is None:
            continue
        callbacks = entry.get("emit", {}).get("callbacks", [])
        impl = item.get("impl") or {}
        base = pointer("components", index, "impl")

        file_name = impl.get("file")
        if "file" in impl and (not isinstance(file_name, str) or not file_name):
            errors.append(issue(E.SCHEMA_INVALID, base + pointer("file"), "impl.file 必须是非空字符串"))

        for key in sorted(impl):
            if key == "file":
                continue
            if key not in callbacks:
                errors.append(
                    issue(
                        E.IMPL_NAME_INVALID,
                        base + pointer(key),
                        f"{entry['id']} 没有名为 {key!r} 的回调",
                        f"可用槽位：{', '.join(callbacks) or '无'}",
                    )
                )
                continue
            value = impl[key]
            if (
                not isinstance(value, str)
                or not is_valid_c_identifier(value)
                or value.startswith("efw_")
                or value.startswith("g_efw_")
            ):
                errors.append(
                    issue(
                        E.IMPL_NAME_INVALID,
                        base + pointer(key),
                        f"impl.{key} 必须是合法 C 标识符，且不能以 efw_/g_efw_ 开头",
                        f"例如 {item.get('id')}_{key}",
                    )
                )

        for slot in callbacks:
            explicit = impl.get(slot)
            name = explicit if isinstance(explicit, str) and explicit else f"{item.get('id')}_{slot}"
            if name in seen:
                errors.append(
                    issue(
                        E.IMPL_NAME_DUPLICATE,
                        base + pointer(slot),
                        f"函数名 {name} 与 {seen[name]} 冲突",
                        f"用 impl.{slot} 指定其他名称",
                    )
                )
            else:
                seen[name] = f"组件 {item.get('id')}"


def _generated_extras(project: model.Project) -> list[dict]:
    generated = project.generated_dir()
    manifest = generated / ".efw-manifest"
    if not generated.is_dir() or not manifest.is_file():
        return []
    try:
        listed = set(json.loads(manifest.read_text(encoding="utf-8")).get("files", []))
    except (json.JSONDecodeError, OSError):
        return []
    known = listed | {".efw-manifest", ".efw-orphan"}
    warnings = []
    for path in sorted(generated.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(generated).as_posix()
        if relative not in known:
            warnings.append(
                issue(
                    E.GENERATED_EXTRA_FILE,
                    None,
                    f"生成目录里存在非生成文件：{relative}",
                    "移出 generated/，或删除",
                )
            )
    return warnings
