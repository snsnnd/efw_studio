"""efw-studio 命令行：argparse、命令分派、退出码与双呈现。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

from . import STUDIO_VERSION
from . import builder, checker, doctor, generator, importer, keil, model, templates
from . import errors as E
from .catalog import Catalog, find_efw_root
from .errors import StudioError, issue, pointer
from .ids import is_valid_id, is_valid_type_id
from .model import Project, write_json_atomic
from .output import Reporter

DEVICE_KINDS = ("hal", "sensor", "actuator")
DEFAULT_APP = model.DEFAULT_APP


# ---------------------------------------------------------------- 基础设施


class _Parser(argparse.ArgumentParser):
    """把 argparse 的用法错误转成统一错误结构。"""

    def error(self, message):  # noqa: D401 - argparse 钩子
        raise StudioError(
            E.BAD_USAGE,
            message,
            hint=self.format_usage().strip(),
            exit_code=E.EXIT_USAGE,
        )


def _pair(text: str) -> tuple[str, str]:
    if "=" not in text:
        raise StudioError(E.BAD_USAGE, f"{text!r} 应为 key=value", exit_code=E.EXIT_USAGE)
    key, value = text.split("=", 1)
    key = key.strip()
    if not key:
        raise StudioError(E.BAD_USAGE, f"{text!r} 缺少 key", exit_code=E.EXIT_USAGE)
    return key, value.strip()


def _split_io(reference: str) -> tuple[str, str] | None:
    if not isinstance(reference, str) or ":" not in reference:
        return None
    kind, name = reference.split(":", 1)
    if kind not in ("hal", "comm") or not name:
        return None
    return kind, name


def _load_project() -> Project:
    return Project.load()


def _catalog_for(project: Project) -> Catalog:
    raw = project.data.get("efw", {}).get("path")
    if raw:
        root = Path(raw)
        root = root if root.is_absolute() else project.root / root
        if (root / "catalog" / "components.json").is_file():
            return Catalog.load(root)
    return Catalog.load(find_efw_root(project.root))


def _structure_check(project: Project, reporter: Reporter) -> int:
    """结构校验：通过返回 0，否则输出问题并返回对应退出码。"""
    errors = model.validate_structure(project.data)
    if errors:
        return reporter.fail(errors)
    return E.EXIT_OK


def _error_key(item: dict) -> tuple:
    return item.get("code"), item.get("message")


def _new_errors(before: list[dict], after: list[dict]) -> list[dict]:
    seen = {_error_key(item) for item in before}
    return [item for item in after if _error_key(item) not in seen]


def _validate_all(project: Project, catalog: Catalog) -> tuple[list[dict], list[dict]]:
    return checker.validate(project, catalog)


def _reject_introduced(project: Project, catalog: Catalog, reporter: Reporter) -> bool:
    """变更后若出现新的阻断错误则拒绝（同一 Project 对象已被修改）。"""
    errors, warnings = _validate_all(project, catalog)
    if errors:
        reporter.fail(errors, warnings)
        return False
    return True


def _parse_io_ref(project: Project, reference: str, roles: list[str], path: str) -> None:
    parts = _split_io(reference)
    if parts is None:
        raise StudioError(
            E.UNKNOWN_IO,
            f"IO 引用 {reference!r} 格式应为 hal:<name> 或 comm:<name>",
            path=path,
        )
    kind, name = parts
    if kind not in roles:
        raise StudioError(
            E.UNKNOWN_IO,
            f"IO {reference!r} 的类型 {kind} 不在允许范围 {'/'.join(roles)}",
            path=path,
        )
    target = project.component(name)
    if target is None:
        raise StudioError(
            E.UNKNOWN_IO,
            f"IO 引用的实例 {name!r} 不存在",
            path=path,
            hint=f"efw add --type {kind}.adc --id {name}",
        )
    if target[1].get("type", "").split(".", 1)[0] != kind:
        raise StudioError(E.UNKNOWN_IO, f"实例 {name!r} 的类型不是 {kind}", path=path)


# ---------------------------------------------------------------- 编辑操作


def _do_add(project: Project, catalog: Catalog, component_id: str, type_id: str) -> dict:
    if not is_valid_id(component_id):
        raise StudioError(
            E.BAD_ID,
            f"id {component_id!r} 不符合 [a-z][a-z0-9_]*",
            hint="例如 line1、pid_l",
        )
    if not is_valid_type_id(type_id):
        raise StudioError(E.BAD_USAGE, f"组件类型 {type_id!r} 格式不正确", exit_code=E.EXIT_USAGE)
    entry = catalog.get(type_id)
    found = project.component(component_id)
    if found is not None:
        raise StudioError(
            E.DUPLICATE_ID,
            f"组件 id {component_id!r} 已存在",
            path=pointer("components", found[0], "id"),
            hint="换一个 id，或加 --if-not-exists",
        )

    item: dict = {"id": component_id, "type": type_id}
    defaults = Catalog.instance_defaults(entry)
    if defaults:
        item["params"] = defaults
    if entry.get("io"):
        item["io"] = {}
    if entry["kind"] in DEVICE_KINDS:
        item["impl"] = {"file": f"Core/Src/{component_id}_impl.c"}
    project.components.append(item)
    return {
        "id": component_id,
        "type": type_id,
        "params": defaults,
        "next": _add_next_step(entry, component_id),
    }


def _add_next_step(entry: dict, component_id: str) -> str | None:
    main = (entry.get("io") or {}).get("main")
    if main and main.get("required"):
        roles = main.get("roles", []) or ["hal"]
        return f"efw bind --id {component_id} --main {roles[0]}:<name>"
    return None


def _do_rm(project: Project, catalog: Catalog, component_id: str) -> dict:
    index, item = project.require_component(component_id)
    referrers = []
    for other in project.components:
        if other is item:
            continue
        entry = catalog.entries.get(other.get("type"))
        required = entry.get("requires", {}).get("components", []) if entry else []
        if component_id in required or item.get("type") in required:
            referrers.append(other.get("id"))
    for other in project.components:
        if other is item:
            continue
        io = other.get("io") or {}
        refs = [io.get("main")] + list(io.get("extra") or [])
        if any(_split_io(ref) and _split_io(ref)[1] == component_id for ref in refs if ref):
            referrers.append(other.get("id"))
    if referrers:
        names = ", ".join(sorted(set(filter(None, referrers))))
        raise StudioError(
            E.UNKNOWN_COMPONENT,
            f"{component_id} 仍被 {names} 引用，不能删除",
            path=pointer("components", index, "id"),
            hint=f"先删除引用者：efw rm --id {sorted(set(filter(None, referrers)))[0]}",
        )
    project.components.pop(index)
    return {"id": component_id, "type": item.get("type"), "removed": True}


def _do_bind(
    project: Project, catalog: Catalog, component_id: str, main: str | None, extra: list[str]
) -> dict:
    index, item = project.require_component(component_id)
    entry = catalog.get(item["type"])
    spec = entry.get("io")
    if not spec:
        raise StudioError(
            E.UNKNOWN_IO,
            f"{entry['id']} 不接受 IO 绑定",
            path=pointer("components", index, "io"),
        )

    io: dict = dict(item.get("io") or {})
    base = pointer("components", index, "io")
    main_spec = spec.get("main")
    if main:
        if main_spec is None:
            raise StudioError(E.UNKNOWN_IO, f"{entry['id']} 没有主 IO", path=base + pointer("main"))
        _parse_io_ref(project, main, main_spec.get("roles", []), base + pointer("main"))
        io["main"] = main
    elif main_spec and main_spec.get("required") and not io.get("main"):
        roles = main_spec.get("roles", []) or ["hal"]
        raise StudioError(
            E.IO_REQUIRED,
            f"{entry['id']} 需要主 IO（{'/'.join(roles)}）",
            path=base + pointer("main"),
            hint=f"efw bind --id {component_id} --main {roles[0]}:<name>",
        )

    extra_specs = spec.get("extra", [])
    if len(extra) > len(extra_specs):
        raise StudioError(
            E.TOO_MANY_EXTRA,
            f"{entry['id']} 最多 {len(extra_specs)} 个附加 IO，实际 {len(extra)} 个",
            path=base + pointer("extra"),
        )
    for position, reference in enumerate(extra):
        _parse_io_ref(
            project,
            reference,
            extra_specs[position].get("roles", []),
            base + pointer("extra", position),
        )
    if extra:
        io["extra"] = extra
    if not main and not extra:
        raise StudioError(E.BAD_USAGE, "没有指定要绑定的 IO", exit_code=E.EXIT_USAGE)

    item["io"] = io
    main_text = io.get("main", "-")
    return {"id": component_id, "io": io, "main": main_text, "extra": io.get("extra", [])}


def _coerce_param(spec: dict, raw: str) -> object:
    key = spec["key"]
    kind = spec["type"]
    try:
        if kind == "int":
            value: object = int(raw)
        elif kind == "float":
            value = float(raw)
        elif kind == "bool":
            lowered = raw.strip().lower()
            if lowered in ("1", "true", "yes", "on"):
                value = True
            elif lowered in ("0", "false", "no", "off"):
                value = False
            else:
                raise ValueError(raw)
        else:
            value = raw
    except ValueError:
        raise StudioError(E.PARAM_TYPE, f"{key} 需要 {kind}，实际是 {raw!r}")
    if checker._out_of_range(spec, value):
        raise StudioError(
            E.PARAM_RANGE,
            f"{key}={value!r} 超出允许范围",
            hint=_range_hint(spec),
        )
    return value


def _range_hint(spec: dict) -> str:
    if spec.get("enum") is not None:
        return "可选值：" + " / ".join(str(item) for item in spec["enum"])
    return f"范围 {spec.get('min', '-inf')}..{spec.get('max', '+inf')}"


def _do_set_params(
    project: Project, catalog: Catalog, component_id: str, pairs: list[str]
) -> dict:
    index, item = project.require_component(component_id)
    entry = catalog.get(item["type"])
    instance_specs = Catalog.instance_params(entry)
    config_keys = {param["key"] for param in entry.get("params", []) if param.get("scope") == "config"}
    params = item.setdefault("params", {})
    applied = {}
    for text in pairs:
        key, raw = _pair(text)
        if key in config_keys:
            raise StudioError(
                E.SCOPE_MISMATCH,
                f"{key} 是编译期参数，不能写在实例 params 中",
                path=pointer("components", index, "params", key),
                hint="v1 编译期参数取 library 默认值；用 efw set --module / --capacity",
            )
        spec = instance_specs.get(key)
        if spec is None:
            raise StudioError(
                E.UNKNOWN_PARAM,
                f"{entry['id']} 未声明参数 {key!r}",
                path=pointer("components", index, "params", key),
                hint=f"efw catalog show {entry['id']}",
            )
        value = _coerce_param(spec, raw)
        params[key] = value
        applied[key] = value
    return {"id": component_id, "params": applied}


def _do_set_module(project: Project, catalog: Catalog, pairs: list[str]) -> dict:
    defaults = catalog.config_defaults()
    valid = {key[len("EFW_ENABLE_"):].lower() for key in defaults if key.startswith("EFW_ENABLE_")}
    modules = project.data.setdefault("modules", {})
    applied = {}
    for text in pairs:
        key, raw = _pair(text)
        if key not in valid:
            raise StudioError(
                E.UNKNOWN_PARAM,
                f"未知模块 {key!r}",
                path=pointer("modules", key),
                hint="可用：" + " / ".join(sorted(valid)),
            )
        if raw not in ("0", "1"):
            raise StudioError(E.BAD_USAGE, f"模块开关只能是 0 或 1，实际 {raw!r}", exit_code=E.EXIT_USAGE)
        modules[key] = raw == "1"
        applied[key] = modules[key]
    return {"modules": applied}


def _do_set_capacity(project: Project, catalog: Catalog, pairs: list[str]) -> dict:
    valid = {key: macro for key, (_name, macro) in checker.CAPACITY_KEYS.items()}
    capacity = project.data.setdefault("capacity", {})
    applied = {}
    for text in pairs:
        key, raw = _pair(text)
        if key not in valid:
            raise StudioError(
                E.UNKNOWN_PARAM,
                f"未知容量项 {key!r}",
                path=pointer("capacity", key),
                hint="可用：" + " / ".join(sorted(valid)),
            )
        try:
            value = int(raw)
        except ValueError:
            raise StudioError(E.PARAM_TYPE, f"capacity.{key} 需要整数，实际 {raw!r}")
        if value < 0:
            raise StudioError(E.PARAM_RANGE, f"capacity.{key} 不能为负数")
        capacity[key] = value
        applied[key] = value
    return {"capacity": applied}


# ---------------------------------------------------------------- 命令实现


def cmd_new(args, reporter: Reporter) -> int:
    root = Path.cwd()
    target = root / model.PROJECT_NAME
    if target.exists():
        raise StudioError(
            E.SCHEMA_INVALID,
            "当前目录已存在 efw.project.json",
            path=pointer(),
            hint="efw ls 查看现有工程",
        )
    if not args.name.strip():
        raise StudioError(E.BAD_USAGE, "--name 不能为空", exit_code=E.EXIT_USAGE)
    if args.core not in checker.CORES:
        raise StudioError(
            E.TARGET_UNSUPPORTED,
            f"内核 {args.core!r} 低于 ARMv7-M，库无法提供无锁原子操作",
            hint="改用 cortex-m3 / cortex-m4 / cortex-m7",
        )
    if not checker._is_project_relative(args.app):
        raise StudioError(
            E.PATH_INVALID,
            f"--app 必须是工程内的相对路径：{args.app!r}",
            path=pointer("sources", "app"),
            hint="不要使用绝对路径、盘符或 ..",
            exit_code=E.EXIT_USAGE,
        )

    efw_root = find_efw_root(root)
    catalog = Catalog.load(efw_root)
    relative = relative_path(efw_root, root)
    data = {
        "schema": model.SUPPORTED_SCHEMA,
        "generator": f"efw-studio {STUDIO_VERSION}",
        "name": args.name,
        "efw": {"path": relative, "version": catalog.version},
        "target": {
            "mcu": args.target,
            "core": args.core,
            "toolchain": args.toolchain,
            "flash_kb": args.flash,
            "ram_kb": args.ram,
        },
        "sources": {"app": args.app, "generated_dir": "generated"},
        "components": [],
    }
    if args.in_place:
        data["in_place"] = True
    write_json_atomic(target, data)
    created = [model.PROJECT_NAME]

    if not args.in_place:
        project = Project(target, data)
        generated = project.generated_dir()
        generated.mkdir(parents=True, exist_ok=True)
        created.append(relative_path(generated, root) + "/")
        app = project.app_path()
        if not app.is_file():
            digest = generator.source_hash(project, catalog)[:8]
            content = templates.main_source(digest, catalog.version)
            app.parent.mkdir(parents=True, exist_ok=True)
            app.write_text(content, encoding="utf-8", newline="\n")
            created.append(relative_path(app, root))

    summary = {
        "name": args.name,
        "project": model.PROJECT_NAME,
        "target": data["target"],
        "created": created,
    }
    return reporter.ok(
        summary,
        [
            f"已创建工程 {args.name}（{args.target} / {args.core}）",
            "  下一步：efw add --type sensor.line_tracking --id line1",
        ],
    )


def cmd_import(args, reporter: Reporter) -> int:
    if args.sync:
        return _cmd_sync(args, reporter)
    summary = importer.import_stm32(
        args.path,
        name=args.name,
        mcu=args.mcu,
        core=args.core,
        flash=args.flash,
        ram=args.ram,
        app=args.app,
    )
    warnings = summary.pop("warnings")
    if not reporter.json_mode:
        for item in warnings:
            reporter.notice("! " + Reporter._detail(item))
    target = summary["target"]
    sources = summary["sources"]
    components = summary.get("components") or []
    lines = [
        f"已导入工程 {summary['name']}（{target['mcu']} / {target['core']}）",
        f"  Flash {target['flash_kb']} KB，RAM {target['ram_kb']} KB",
        f"  应用入口：{sources['app']}",
        f"  生命周期入口：{sources['platform_init']}",
    ]
    if components:
        peripherals = [item for item in components if item["type"] != "hal.gpio"]
        gpio = [item["id"] for item in components if item["type"] == "hal.gpio"]
        parts = []
        if peripherals:
            parts.append("、".join(f"{item['id']}({item['type'].split('.', 1)[1]})" for item in peripherals))
        if gpio:
            parts.append(f"GPIO {len(gpio)} 个")
        lines.append("  已映射组件：" + "；".join(parts))
        if summary.get("capacity"):
            capacity = "，".join(f"{key}={value}" for key, value in summary["capacity"].items())
            lines.append(f"  已提升容量：{capacity}")
        lines.append("  下一步：efw gen")
    else:
        lines.append("  下一步：efw add --type <catalog-id> --id <name>")
    hardware = summary.get("hardware") or {}
    pins = hardware.get("pins") or []
    if pins:
        lines.append(f"  已配置引脚：{len(pins)} 个（清单见 hardware，引脚仍由 CubeMX 维护）")
    if summary.get("keil_project"):
        lines.append(f"  Keil：efw keil --uvprojx {summary['keil_project']} --write")
    return reporter.ok(summary, lines, warnings=warnings)


def relative_path(path: Path, base: Path) -> str:
    return model.relative_posix(path, base)


def _cmd_sync(args, reporter: Reporter) -> int:
    summary = importer.sync_stm32(args.path)
    warnings = summary.pop("warnings")
    if not reporter.json_mode:
        for item in warnings:
            reporter.notice("! " + Reporter._detail(item))
    changes = summary["changes"]
    if not changes:
        return reporter.ok(
            summary,
            f"引脚与 .ioc 一致（{summary['components']} 个组件，无变更）",
            warnings=warnings,
        )
    lines = [f"已同步工程 {summary['name']}：{len(changes)} 处变更"]
    for item in changes:
        mark = "+" if item["op"] == "add" else "~"
        lines.append(f"  {mark} {item['id']} {item['detail']}")
    return reporter.ok(summary, lines, warnings=warnings)


def cmd_ls(args, reporter: Reporter) -> int:
    project = _load_project()
    code = _structure_check(project, reporter)
    if code:
        return code
    components = sorted(project.components, key=lambda item: item.get("id", ""))
    rows = []
    for item in components:
        io = item.get("io") or {}
        rows.append(
            {
                "id": item.get("id"),
                "type": item.get("type"),
                "main_io": io.get("main") or "",
                "params": len(item.get("params") or {}),
            }
        )
    if not reporter.json_mode:
        lines = [f"共 {len(rows)} 个组件"]
        width_id = max([len(row["id"] or "") for row in rows] + [2])
        width_type = max([len(row["type"] or "") for row in rows] + [4])
        for row in rows:
            lines.append(
                "  "
                + row["id"].ljust(width_id)
                + "  "
                + row["type"].ljust(width_type)
                + "  "
                + (row["main_io"] or "-")
                + f"  {row['params']} 个参数"
            )
        return reporter.ok({"components": rows}, lines)
    return reporter.ok({"components": rows})


def cmd_show(args, reporter: Reporter) -> int:
    project = _load_project()
    code = _structure_check(project, reporter)
    if code:
        return code
    index, item = project.require_component(args.id)
    catalog = _catalog_for(project)
    entry = catalog.get(item["type"])
    params = dict(Catalog.instance_defaults(entry))
    params.update(item.get("params") or {})
    payload = {
        "id": item.get("id"),
        "type": item.get("type"),
        "io": item.get("io") or {},
        "params": params,
    }
    if item.get("impl"):
        payload["impl"] = item["impl"]
    reporter.json(payload)
    return E.EXIT_OK


def cmd_add(args, reporter: Reporter) -> int:
    project = _load_project()
    code = _structure_check(project, reporter)
    if code:
        return code
    catalog = _catalog_for(project)
    existing = project.component(args.id)
    if existing is not None and args.if_not_exists:
        return reporter.ok(
            {"id": args.id, "type": existing[1].get("type"), "created": False},
            f"组件 {args.id} 已存在，未做修改",
        )
    before_count = len(project.components)
    try:
        summary = _do_add(project, catalog, args.id, args.type)
    except StudioError as exc:
        return reporter.fail([exc.as_issue()], exit_code=exc.exit_code)
    project.save()
    text = [f"已添加 {args.type}，id={args.id}"]
    if summary["next"]:
        text.append("  主 IO 未绑定，下一步：" + summary["next"])
    errors, _ = _validate_all(project, catalog)
    prefix = pointer("components", before_count) + "/"
    conflicts = [
        item
        for item in errors
        if item.get("code") == E.RESOURCE_CONFLICT and (item.get("path") or "").startswith(prefix)
    ]
    for item in conflicts:
        reporter.notice("! " + Reporter._detail(item))
    summary["created"] = True
    return reporter.ok(summary, text, warnings=conflicts)


def cmd_rm(args, reporter: Reporter) -> int:
    project = _load_project()
    code = _structure_check(project, reporter)
    if code:
        return code
    catalog = _catalog_for(project)
    try:
        summary = _do_rm(project, catalog, args.id)
    except StudioError as exc:
        return reporter.fail([exc.as_issue()], exit_code=exc.exit_code)
    project.save()
    return reporter.ok(summary, f"已删除 {args.id}")


def cmd_bind(args, reporter: Reporter) -> int:
    project = _load_project()
    code = _structure_check(project, reporter)
    if code:
        return code
    catalog = _catalog_for(project)
    extra = [part.strip() for part in (args.extra or "").split(",") if part.strip()]
    try:
        summary = _do_bind(project, catalog, args.id, args.main, extra)
    except StudioError as exc:
        return reporter.fail([exc.as_issue()], exit_code=exc.exit_code)
    project.save()
    detail = "主 IO → " + summary["main"]
    if summary["extra"]:
        detail += "，附加 IO " + ", ".join(summary["extra"])
    return reporter.ok(summary, f"已绑定 {args.id} {detail}")


def cmd_set(args, reporter: Reporter) -> int:
    project = _load_project()
    code = _structure_check(project, reporter)
    if code:
        return code
    catalog = _catalog_for(project)
    modes = [bool(args.param), bool(args.module), bool(args.capacity)]
    if sum(modes) != 1:
        raise StudioError(
            E.BAD_USAGE,
            "set 需要 --param / --module / --capacity 三者之一",
            hint="efw set --id line1 --param channel_count=8",
            exit_code=E.EXIT_USAGE,
        )
    before_errors, _ = _validate_all(project, catalog)
    try:
        if args.param:
            if not args.id:
                raise StudioError(E.BAD_USAGE, "set --param 需要 --id", exit_code=E.EXIT_USAGE)
            summary = _do_set_params(project, catalog, args.id, args.param)
            text = f"已设置 {args.id}：" + ", ".join(f"{k}={v}" for k, v in summary["params"].items())
        elif args.module:
            summary = _do_set_module(project, catalog, args.module)
            text = "已设置模块：" + ", ".join(f"{k}={int(v)}" for k, v in summary["modules"].items())
        else:
            summary = _do_set_capacity(project, catalog, args.capacity)
            text = "已设置容量：" + ", ".join(f"{k}={v}" for k, v in summary["capacity"].items())
    except StudioError as exc:
        return reporter.fail([exc.as_issue()], exit_code=exc.exit_code)
    after_errors, after_warnings = _validate_all(project, catalog)
    introduced = _new_errors(before_errors, after_errors)
    if introduced:
        return reporter.fail(introduced, after_warnings)
    project.save()
    return reporter.ok(summary, text)


def cmd_patch(args, reporter: Reporter) -> int:
    project = _load_project()
    code = _structure_check(project, reporter)
    if code:
        return code
    catalog = _catalog_for(project)
    path = Path(args.file)
    if not path.is_file():
        raise StudioError(E.BAD_USAGE, f"patch 文件不存在：{args.file}", exit_code=E.EXIT_USAGE)
    try:
        ops = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StudioError(E.BAD_USAGE, f"patch 文件不是合法 JSON：{exc}", exit_code=E.EXIT_USAGE)
    if not isinstance(ops, list):
        raise StudioError(E.BAD_USAGE, "patch 文件顶层必须是数组", exit_code=E.EXIT_USAGE)

    working = Project(project.path, project.to_dict())
    summaries = []
    for position, op in enumerate(ops):
        if not isinstance(op, dict):
            raise StudioError(E.BAD_USAGE, f"patch 第 {position + 1} 项必须是对象", exit_code=E.EXIT_USAGE)
        name = op.get("op")
        try:
            if name == "add":
                component = op.get("component") or {}
                if not isinstance(component, dict):
                    raise StudioError(E.BAD_USAGE, "component 必须是对象", exit_code=E.EXIT_USAGE)
                summaries.append(
                    _do_add(working, catalog, component.get("id", ""), component.get("type", ""))
                )
            elif name == "rm":
                summaries.append(_do_rm(working, catalog, op.get("id", "")))
            elif name == "bind":
                io = op.get("io") or {}
                if not isinstance(io, dict):
                    raise StudioError(E.BAD_USAGE, "io 必须是对象", exit_code=E.EXIT_USAGE)
                extra = io.get("extra")
                if extra is not None and not isinstance(extra, list):
                    raise StudioError(E.BAD_USAGE, "io.extra 必须是数组", exit_code=E.EXIT_USAGE)
                summaries.append(
                    _do_bind(
                        working,
                        catalog,
                        op.get("id", ""),
                        io.get("main"),
                        list(extra or []),
                    )
                )
            elif name == "set":
                params = op.get("params") or {}
                if not isinstance(params, dict):
                    raise StudioError(E.BAD_USAGE, "params 必须是对象", exit_code=E.EXIT_USAGE)
                pairs = [f"{key}={value}" for key, value in params.items()]
                summaries.append(_do_set_params(working, catalog, op.get("id", ""), pairs))
            else:
                raise StudioError(
                    E.BAD_USAGE,
                    f"op={name!r} 不支持（add/rm/bind/set）",
                    exit_code=E.EXIT_USAGE,
                )
        except StudioError as exc:
            item = exc.as_issue()
            item["message"] = f"第 {position + 1} 项：{item['message']}"
            return reporter.fail([item], exit_code=exc.exit_code)

    if not _reject_introduced(working, catalog, reporter):
        return E.EXIT_FAIL

    changes = model.flatten_changes(project.data, working.data)
    if args.dry_run:
        return reporter.ok(
            {"dry_run": True, "changes": changes},
            [f"将应用 {len(changes)} 处变更（未落盘）"] + [f"  {item['op']} {item['path']}" for item in changes],
        )
    write_json_atomic(working.path, working.data)
    return reporter.ok(
        {"applied": len(ops), "changes": changes},
        [f"已应用 {len(ops)} 个操作，{len(changes)} 处变更"] + [f"  {item['op']} {item['path']}" for item in changes],
    )


def cmd_check(args, reporter: Reporter) -> int:
    project = _load_project()
    catalog = _catalog_for(project)
    errors, warnings = _validate_all(project, catalog)
    if errors:
        return reporter.fail(errors, warnings)
    if not reporter.json_mode:
        for item in warnings:
            reporter.notice("! " + Reporter._detail(item))
    return reporter.ok(
        {"components": len(project.components), "errors": 0, "warnings": len(warnings)},
        f"校验通过（{len(project.components)} 个组件，{len(warnings)} 条提示）",
        warnings=warnings,
    )


def _generated_errors(project: Project, names: list[str]) -> list[dict]:
    generated = project.sources.get("generated_dir", model.DEFAULT_GENERATED_DIR)
    errors = []
    for name in names:
        path = f"{generated}/{name}"
        missing = not (project.root / path).is_file()
        errors.append(
            issue(
                E.GENERATED_MODIFIED,
                path,
                f"生成物缺失：{path}" if missing else f"{name} 与工程不同步",
                "efw gen",
            )
        )
    return errors


def cmd_gen(args, reporter: Reporter) -> int:
    project = _load_project()
    catalog = _catalog_for(project)
    try:
        result = generator.generate(project, catalog, check=args.check, dry_run=args.dry_run)
    except E.ValidationFailed as exc:
        return reporter.fail(exc.issues, exit_code=exc.exit_code)
    except StudioError as exc:
        return reporter.fail([exc.as_issue()], exit_code=exc.exit_code)

    if args.check:
        if result.differences:
            return reporter.fail(_generated_errors(project, result.differences))
        return reporter.ok({"in_sync": True, "differences": []}, "生成物与工程一致")

    if not reporter.json_mode:
        for item in result.warnings:
            reporter.notice("! " + Reporter._detail(item))

    if args.dry_run:
        return reporter.ok(
            {
                "dry_run": True,
                "written": result.written,
                "removed": result.removed,
                "created": result.created,
            },
            [f"将写入 {len(result.written)} 个文件（未落盘）"]
            + [f"  {name}" for name in result.written]
            + ([f"  新增 {name}" for name in result.created] if result.created else []),
            warnings=result.warnings,
        )

    text = [f"已生成 {len(result.written)} 个文件（sha256:{result.hash[:8]}）"]
    text.extend(f"  新增 {name}" for name in result.created)
    text.extend(f"  删除 {name}" for name in result.removed)
    return reporter.ok(
        {
            "hash": result.hash,
            "written": result.written,
            "removed": result.removed,
            "created": result.created,
        },
        text,
        warnings=result.warnings,
    )


def cmd_diff(args, reporter: Reporter) -> int:
    project = _load_project()
    catalog = _catalog_for(project)
    result = generator.generate(project, catalog, check=True)
    if result.differences:
        return reporter.fail(_generated_errors(project, result.differences))
    return reporter.ok({"in_sync": True, "differences": []}, "工程声明与生成物一致")


def cmd_build(args, reporter: Reporter) -> int:
    project = _load_project()
    if not args.no_gen:
        catalog = _catalog_for(project)
        try:
            generated = generator.generate(project, catalog)
        except E.ValidationFailed as exc:
            return reporter.fail(exc.issues, exit_code=exc.exit_code)
        except StudioError as exc:
            return reporter.fail([exc.as_issue()], exit_code=exc.exit_code)
        if not reporter.json_mode:
            reporter.notice(f"生成物已同步（sha256:{generated.hash[:8]}）")
    try:
        result = builder.build(project, verbose=args.verbose)
    except StudioError as exc:
        return reporter.fail([exc.as_issue()], exit_code=exc.exit_code)

    errors = [item for item in result.diagnostics if item.get("severity") == "error"]
    warnings = [item for item in result.diagnostics if item.get("severity") != "error"]
    payload = {
        "ok": result.ok,
        "summary": {"errors": len(errors), "warnings": len(warnings)},
        "diagnostics": result.diagnostics,
        "log": result.log_path,
    }
    if result.size:
        payload["size"] = result.size
    if result.artifacts:
        payload["artifacts"] = result.artifacts
    if reporter.json_mode:
        reporter.json(payload)
    elif result.ok:
        detail = f"构建通过（{len(warnings)} 条警告），日志 {result.log_path}"
        if result.size:
            detail += (
                f"\n  目标尺寸：Flash {result.size['flash_bytes']}/{result.size['flash_limit']} B，"
                f"RAM {result.size['ram_bytes']}/{result.size['ram_limit']} B"
            )
            detail += f"\n  产物：{', '.join(result.artifacts.values())}"
        reporter.ok(payload, detail)
    else:
        reporter.notice(f"✗ 构建失败（{len(errors)} 个错误）")
        for item in result.diagnostics[:20]:
            location = item.get("file") or ""
            if item.get("line"):
                location += f":{item['line']}"
            prefix = f"  {location} " if location else "  "
            reporter.notice(f"{prefix}[{item.get('code', '')}] {item.get('message', '')}")
        reporter.notice(f"  完整日志：{result.log_path}")
        if args.verbose and (project.root / result.log_path).is_file():
            reporter.notice((project.root / result.log_path).read_text(encoding="utf-8"))
    return E.EXIT_OK if result.ok else E.EXIT_FAIL


def cmd_keil(args, reporter: Reporter) -> int:
    project = _load_project()
    catalog = _catalog_for(project)
    errors, warnings = checker.validate(project, catalog)
    if errors:
        return reporter.fail(errors, warnings, headline="工程校验未通过")
    manifest = generator.keil_manifest(project, catalog)

    if not (args.write or args.uvprojx or args.build):
        payload = {"ok": True, **manifest}
        if reporter.json_mode:
            reporter.json(payload)
            return E.EXIT_OK
        lines = ["  Keil 集成清单（不会修改 .uvprojx）", "  "]
        for title, key in (
            ("源文件", "sources"),
            ("Include 路径", "include_dirs"),
            ("宏定义", "defines"),
            ("编译选项", "options"),
            ("注意", "notes"),
        ):
            lines.append(f"  {title}")
            lines.extend(f"    - {value}" for value in manifest[key])
            lines.append("  ")
        reporter.ok(payload, lines)
        return E.EXIT_OK

    path = Path(args.uvprojx) if args.uvprojx else keil.find_project(project.root)
    if not path.is_absolute():
        path = project.root / path
    if path.suffix.lower() != ".uvprojx":
        raise StudioError(E.BAD_USAGE, f"{path.name} 不是 .uvprojx 文件", exit_code=E.EXIT_USAGE)
    report = keil.apply(project.root, path, manifest, target=args.target, write=args.write)
    build_result = None
    if args.build:
        build_result = keil.build(
            project.root, path, uv4=args.uv4, target=args.target
        )
    payload = {"ok": True, **report}
    if build_result is not None:
        payload["build"] = build_result
        payload["ok"] = build_result["ok"]
        if not build_result["ok"]:
            payload["errors"] = [
                E.issue(
                    E.BUILD_FAILED,
                    None,
                    "Keil 构建失败",
                    f"查看日志 {build_result['log']}",
                )
            ]
    if reporter.json_mode:
        reporter.json(payload)
        return E.EXIT_OK if payload["ok"] else E.EXIT_FAIL

    if report["written"]:
        state = "已写入"
    elif args.write:
        state = "无需修改"
    else:
        state = "预览，未写入"
    lines = [f"  Keil 工程：{report['uvprojx']}（{state}）"]
    check = report["platform_init_check"]
    if check["name"]:
        if check["defined"]:
            lines.append(f"  生命周期入口 {check['name']}：已找到定义")
        else:
            lines.append(f"  生命周期入口 {check['name']}：未在工程源文件中找到定义")
            lines.append(
                "    ! 链接可能报未定义符号；配置 sources.platform_init，"
                "或把板级实现文件加入工程"
            )
    for item in report["targets"]:
        lines.append(f"  目标 {item['name']}")
        added = item["added"]
        if not any(added.values()):
            lines.append("    = 已同步，无需修改")
            continue
        lines.extend(f"    + 源文件 {value}" for value in added["sources"])
        lines.extend(f"    + Include {value}" for value in added["include_dirs"])
        lines.extend(f"    + 宏 {value}" for value in added["defines"])
        lines.extend(f"    + 选项 {value}" for value in added["misc_controls"])
    if build_result is not None:
        errors = "?" if build_result["errors"] is None else build_result["errors"]
        warnings = "?" if build_result["warnings"] is None else build_result["warnings"]
        headline = "构建通过" if build_result["ok"] else "构建失败"
        lines.append(f"  {headline}（{errors} Error(s), {warnings} Warning(s)）")
        lines.append(f"  日志：{build_result['log']}")
    lines.append("  提示：先运行 efw gen，确保清单内的生成文件已存在")
    reporter.ok(payload, lines)
    return E.EXIT_OK if payload["ok"] else E.EXIT_FAIL


def cmd_doctor(args, reporter: Reporter) -> int:
    payload = doctor.run(Path.cwd())
    if reporter.json_mode:
        reporter.json(payload)
    else:
        lines = [
            ("✓" if payload["ok"] else "✗")
            + f" 环境检查（{sum(1 for item in payload['checks'] if item['ok'])}/{len(payload['checks'])} 通过）"
        ]
        for item in payload["checks"]:
            mark = "ok" if item["ok"] else ("!" if not item["required"] else "缺失")
            lines.append(f"  {item['name'].ljust(9)} {mark.ljust(4)} {item['detail']}")
            if item.get("hint") and not item["ok"]:
                lines.append(f"           修复：{item['hint']}")
        reporter.ok(payload, lines)
    return E.EXIT_OK if payload["ok"] else E.EXIT_ENV


def cmd_catalog_list(args, reporter: Reporter) -> int:
    catalog = Catalog.load(find_efw_root())
    entries = catalog.by_kind(getattr(args, "kind", None))
    rows = [{"id": entry["id"], "kind": entry["kind"], "title": entry.get("title", "")} for entry in entries]
    if reporter.json_mode:
        return reporter.ok({"components": rows})
    width = max([len(row["id"]) for row in rows] + [8])
    lines = [f"{len(rows)} 个组件"]
    lines.extend(
        "  " + row["id"].ljust(width) + "  " + row["kind"].ljust(9) + "  " + row["title"] for row in rows
    )
    return reporter.ok({"components": rows}, lines)


def cmd_catalog_show(args, reporter: Reporter) -> int:
    catalog = Catalog.load(find_efw_root())
    entry = catalog.get(args.id)
    reporter.json(entry)
    return E.EXIT_OK


def _schema_payload() -> dict:
    return {
        "tool": "efw-studio",
        "version": STUDIO_VERSION,
        "commands": [
            {"name": "new", "usage": "efw new --name <n> --target <mcu> [--core c] [--flash kb] [--ram kb] [--app path] [--toolchain gcc|arm-none-eabi] [--in-place]"},
            {"name": "import", "usage": "efw import [<dir|.ioc|.uvprojx>] [--sync] [--name n] [--mcu m] [--core c] [--flash kb] [--ram kb] [--app path]"},
            {"name": "ls", "usage": "efw ls [--json]"},
            {"name": "show", "usage": "efw show --id <name> [--json]"},
            {"name": "add", "usage": "efw add --type <catalog-id> --id <name> [--if-not-exists] [--json]"},
            {"name": "rm", "usage": "efw rm --id <name> [--json]"},
            {"name": "bind", "usage": "efw bind --id <name> --main <hal:x> [--extra a,b] [--json]"},
            {"name": "set", "usage": "efw set --id <name> --param k=v | efw set --module k=0|1 | efw set --capacity k=n"},
            {"name": "patch", "usage": "efw patch --file <ops.json> [--dry-run]"},
            {"name": "check", "usage": "efw check [--json]"},
            {"name": "gen", "usage": "efw gen [--check] [--dry-run] [--json]"},
            {"name": "diff", "usage": "efw diff [--json]"},
            {"name": "build", "usage": "efw build [--verbose] [--json]"},
            {"name": "doctor", "usage": "efw doctor [--json]"},
            {"name": "keil", "usage": "efw keil [--uvprojx path] [--target name] [--write] [--build] [--json]"},
            {"name": "catalog list", "usage": "efw catalog list [--kind <k>]"},
            {"name": "catalog show", "usage": "efw catalog show <id>"},
            {"name": "schema", "usage": "efw schema"},
        ],
        "toolchains": list(model.TARGET_TOOLCHAINS),
        "exit_codes": {
            "0": "成功",
            "1": "业务失败",
            "2": "用法错误",
            "3": "环境错误",
            "4": "内部错误",
        },
        "error_codes": [
            E.SCHEMA_INVALID, E.SCHEMA_VERSION, E.BAD_ID, E.DUPLICATE_ID,
            E.UNKNOWN_COMPONENT, E.UNKNOWN_IO, E.IO_REQUIRED, E.TOO_MANY_EXTRA,
            E.UNKNOWN_PARAM, E.SCOPE_MISMATCH, E.PARAM_TYPE, E.PARAM_RANGE,
            E.MODULE_DISABLED, E.CAPACITY_EXCEEDED, E.TARGET_UNSUPPORTED, E.SOURCE_MISSING,
            E.GENERATED_MODIFIED, E.USER_REGION_BROKEN, E.USER_REGION_DROPPED, E.BUILD_FAILED,
            E.KEIL_PROJECT_MISSING, E.KEIL_PROJECT_INVALID, E.KEIL_TARGET_MISSING, E.KEIL_UNSUPPORTED,
            E.RESOURCE_CONFLICT,
            E.TOOLING, E.LIB_NOT_FOUND, E.PARAM_IS_DEFAULT, E.UNUSED_COMPONENT,
            E.GENERATED_EXTRA_FILE, E.HARDWARE_UNMAPPED, E.HARDWARE_DRIFT, E.BAD_USAGE, E.INTERNAL,
        ],
    }


def cmd_schema(args, reporter: Reporter) -> int:
    reporter.json(_schema_payload())
    return E.EXIT_OK


# ---------------------------------------------------------------- 参数解析


def _common() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="以 JSON 输出结果"
    )
    return parser


def build_parser() -> argparse.ArgumentParser:
    common = _common()
    parser = _Parser(
        prog="efw",
        description="EFW Studio：从 efw.project.json 生成、校验并构建 EFW 应用",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument("--version", action="version", version=f"efw-studio {STUDIO_VERSION}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    def add_command(name: str, handler, help_text: str, **kwargs):
        sub = subparsers.add_parser(name, parents=[common], help=help_text, **kwargs)
        sub.set_defaults(handler=handler)
        return sub

    new = add_command("new", cmd_new, "在当前目录建立工程模型")
    new.add_argument("--name", required=True, help="工程名")
    new.add_argument("--target", required=True, help="芯片型号，如 stm32f103c8")
    new.add_argument("--core", default="cortex-m3", help="内核：cortex-m3/m4/m7")
    new.add_argument("--flash", type=int, default=64, help="Flash 容量 KB")
    new.add_argument("--ram", type=int, default=20, help="RAM 容量 KB")
    new.add_argument("--app", default=DEFAULT_APP, help="应用入口，默认 Core/Src/main.c")
    new.add_argument(
        "--toolchain",
        choices=model.TARGET_TOOLCHAINS,
        default="gcc",
        help="gcc=宿主验证构建，arm-none-eabi=裸机目标构建",
    )
    new.add_argument("--in-place", action="store_true", help="只写 efw.project.json，不创建用户源码")

    imp = add_command("import", cmd_import, "从 CubeMX .ioc / Keil 工程导入现有工程")
    imp.add_argument("path", nargs="?", default=".", help="工程目录、.ioc 或 .uvprojx，默认当前目录")
    imp.add_argument("--name", help="工程名，默认取 .ioc 的 ProjectName")
    imp.add_argument("--mcu", help="芯片型号，默认取 .ioc/Keil 的型号")
    imp.add_argument("--core", help="内核，默认按型号推断")
    imp.add_argument("--flash", type=int, help="Flash 容量 KB")
    imp.add_argument("--ram", type=int, help="RAM 容量 KB")
    imp.add_argument("--app", help="应用入口，默认 Core/Src/main.c")
    imp.add_argument("--sync", action="store_true", help="按现有 .ioc 刷新引脚与外设，不重建工程")

    add_command("ls", cmd_ls, "列出组件实例")
    show = add_command("show", cmd_show, "显示单个实例的完整配置")
    show.add_argument("--id", required=True)

    add = add_command("add", cmd_add, "添加组件实例")
    add.add_argument("--type", required=True, help="catalog 类型，如 sensor.line_tracking")
    add.add_argument("--id", required=True)
    add.add_argument("--if-not-exists", action="store_true", help="已存在时视为成功")

    rm = add_command("rm", cmd_rm, "删除组件实例")
    rm.add_argument("--id", required=True)

    bind = add_command("bind", cmd_bind, "绑定 IO")
    bind.add_argument("--id", required=True)
    bind.add_argument("--main", help="主 IO，格式 hal:<name> 或 comm:<name>")
    bind.add_argument("--extra", help="附加 IO，逗号分隔")

    set_cmd = add_command("set", cmd_set, "设置参数、模块开关或容量")
    set_cmd.add_argument("--id")
    set_cmd.add_argument("--param", action="append", metavar="k=v")
    set_cmd.add_argument("--module", action="append", metavar="k=0|1")
    set_cmd.add_argument("--capacity", action="append", metavar="k=n")

    # patch 属于自动化命令，不出现在常用 help 中
    patch = subparsers.add_parser("patch", parents=[common])
    patch.set_defaults(handler=cmd_patch)
    patch.add_argument("--file", required=True)
    patch.add_argument("--dry-run", action="store_true")

    add_command("check", cmd_check, "全量校验")

    gen = add_command("gen", cmd_gen, "生成 generated/ 内容")
    gen.add_argument("--check", action="store_true", help="只判断生成物是否与工程同步")
    gen.add_argument("--dry-run", action="store_true", help="只打印将写入的文件")

    add_command("diff", cmd_diff, "工程声明与生成物差异")

    build = add_command("build", cmd_build, "宿主 CMake + GCC 验证性构建")
    build.add_argument("--verbose", action="store_true", help="回放完整编译日志")
    build.add_argument("--no-gen", action="store_true", help="跳过构建前的自动生成")

    add_command("doctor", cmd_doctor, "环境检查")
    keil_cmd = add_command("keil", cmd_keil, "输出 Keil 集成清单，或把清单并入 .uvprojx")
    keil_cmd.add_argument("--uvprojx", help="指定 .uvprojx，相对工程根目录")
    keil_cmd.add_argument("--target", help="只更新指定目标")
    keil_cmd.add_argument("--write", action="store_true", help="实际写入；缺省只预览")
    keil_cmd.add_argument("--build", action="store_true", help="写入后调用 UV4 批量构建")
    keil_cmd.add_argument("--uv4", help="UV4.exe 路径；缺省读 EFW_UV4 或 PATH")

    catalog_parser = subparsers.add_parser("catalog", parents=[common], help="只读组件目录")
    catalog_parser.set_defaults(handler=cmd_catalog_list)
    catalog_sub = catalog_parser.add_subparsers(dest="catalog_command")
    catalog_list = catalog_sub.add_parser("list", parents=[common], help="列出组件类型")
    catalog_list.set_defaults(handler=cmd_catalog_list)
    catalog_list.add_argument("--kind")
    catalog_show = catalog_sub.add_parser("show", parents=[common], help="显示一个组件类型")
    catalog_show.set_defaults(handler=cmd_catalog_show)
    catalog_show.add_argument("id")

    add_command("schema", cmd_schema, "自描述：命令、退出码与错误码")

    return parser


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in argv
    try:
        args = build_parser().parse_args(argv)
        handler = getattr(args, "handler", None)
        if handler is None:
            raise StudioError(
                E.BAD_USAGE,
                "缺少子命令",
                hint="efw --help 或 efw schema",
                exit_code=E.EXIT_USAGE,
            )
        return handler(args, Reporter(json_mode=bool(getattr(args, "json", False))))
    except StudioError as exc:
        return Reporter(json_mode=json_mode).fail([exc.as_issue()], exit_code=exc.exit_code)
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception:  # noqa: BLE001 - CLI 顶层兜底
        traceback.print_exc()
        return E.EXIT_INTERNAL
