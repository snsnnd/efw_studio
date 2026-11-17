"""蓝图 v2 命令行：check / generate（只读预览）、migrate dry-run、inventory。

用法：
    python -m efw_studio.cli check <project>
    python -m efw_studio.cli generate <project> [--json]
    python -m efw_studio.cli migrate <project> --dry-run [--json]
    python -m efw_studio.cli migrate <project> --apply --token <token> --operation-id <id> [--json]
    python -m efw_studio.cli inventory [root] [--json]

退出码：0 通过/就绪/已提交，1 存在 error 诊断、迁移 blocker 或 post-check 失败，2 输入/IO/冲突错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import replace
from pathlib import Path

from efw_studio.compiler.api import CompileOptions, ProjectSnapshot, sort_diagnostics
from efw_studio.compiler.canonical import digest
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.compiler.registry import load_registry
from efw_studio.migration import plan_migration, scan_inventory
from efw_studio.migration.apply import apply_migration
from efw_studio.migration.dryrun import MigrationInputError
from efw_studio.source.c_provider import collect_facts, collect_header_facts
from efw_studio.source.snapshot import build_index, read_source_files
from efw_studio.source.toolchain import (
    build_context,
    collect_record_facts,
    detect_toolchain,
    referenced_record_headers,
)

SOURCE_SUFFIXES = {".c", ".h"}


def _source_paths(root: Path, model: dict) -> list[str]:
    platform = model.get("platform")
    platform = platform if isinstance(platform, dict) else {}
    paths: set[str] = set()
    roots = [item for item in platform.get("scan_roots") or () if isinstance(item, str)]
    for component in model.get("components") or ():
        if not isinstance(component, dict) or component.get("type") != "module":
            continue
        source_dir = component.get("source_dir")
        if isinstance(source_dir, str):
            roots.append(source_dir)
    for relative in dict.fromkeys(roots):
        directory = root / relative
        if not directory.is_dir():
            continue
        for item in sorted(directory.rglob("*")):
            if item.is_file() and item.suffix in SOURCE_SUFFIXES:
                paths.add(item.relative_to(root).as_posix())
    return sorted(paths)


def load_snapshot(
    project: Path,
    *,
    defines: tuple[tuple[str, str], ...] = (),
) -> ProjectSnapshot:
    model_path = project / "efw.json"
    model = json.loads(model_path.read_text(encoding="utf-8"))
    if not isinstance(model, dict):
        raise ValueError("efw.json 顶层必须是对象")
    files, _ = read_source_files(project, _source_paths(project, model))
    context = build_context(model, project, defines)
    toolchain = detect_toolchain()
    facts, index_warnings = collect_facts(files, context, project, toolchain)
    headers = referenced_record_headers(model, files)
    header_facts, header_warnings = collect_header_facts(
        headers,
        context,
        project,
        toolchain,
        known_paths={item.path for item in files},
    )
    facts = (*facts, *header_facts)
    build_hash = digest(
        [
            *[{"path": item.path, "sha256": item.sha256} for item in files],
            {"build": context.as_dict()},
            {"toolchain": toolchain.compiler_id if toolchain is not None else ""},
        ]
    )
    records = collect_record_facts(project, headers, context, toolchain)
    index = build_index(files, facts, build_hash, records)
    warnings = (*index_warnings, *header_warnings)
    if warnings:
        index = replace(index, diagnostics=tuple(sort_diagnostics([*index.diagnostics, *warnings])))
    registry, _ = load_registry()
    platform = model.get("platform")
    return ProjectSnapshot(
        model=model,
        model_revision="working",
        sources=files,
        source_index=index,
        profile=platform if isinstance(platform, dict) else None,
        registry=registry,
    )


def _diagnostic(item) -> dict:
    return {
        "id": item.id,
        "code": item.code,
        "level": item.level,
        "phase": item.phase,
        "message": item.message,
        "hint": item.hint,
        "reason": item.reason,
        "file": item.location.file,
        "json_pointer": item.location.json_pointer,
        "node_id": item.location.node_id,
    }


def _report(diagnostics) -> None:
    for item in diagnostics:
        pointer = f"#{item.location.json_pointer}" if item.location.json_pointer else ""
        level = "warn" if item.level == "warn" else "error"
        print(
            f"{item.code} [{level}] {item.message} [{item.location.file}{pointer}]",
            file=sys.stderr,
        )
        if item.hint:
            print(f"  hint: {item.hint}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="efw", description="蓝图 v2 检查、生成、迁移预检与样本盘点")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "generate"):
        command = subparsers.add_parser(name)
        command.add_argument("project", help="包含 efw.json 的工程目录")
        command.add_argument("--json", action="store_true", help="输出机器可读结果")
    migrate = subparsers.add_parser("migrate", help="v1 → v2 迁移预检与提交")
    migrate.add_argument("project", help="包含 efw.json 的工程目录")
    mode = migrate.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="只生成候选模型与 blocker，不写盘")
    mode.add_argument("--apply", action="store_true", help="按 dry-run token 提交迁移，写入前先备份")
    migrate.add_argument("--token", help="--apply 必需：dry-run 输出的迁移 token")
    migrate.add_argument("--operation-id", help="--apply 必需：幂等操作 ID")
    migrate.add_argument("--json", action="store_true", help="输出机器可读结果")
    migrate.add_argument("--context-type", help="实例 context 或 record 转换上下文的 C 类型，如 SensorContext")
    migrate.add_argument("--context-header", help="上下文声明所在头文件，如 components.h")
    migrate.add_argument("--context-accessor", help="仅 record 转换钩子需要：返回共享上下文指针的已验证函数")
    migrate.add_argument(
        "--define",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="覆盖目标 TU 的预处理宏；可重复",
    )
    inventory = subparsers.add_parser("inventory", help="盘点真实样本的迁移能力缺口")
    inventory.add_argument("root", nargs="?", default="examples", help="扫描根目录，默认 examples")
    inventory.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = parser.parse_args(argv)

    if args.command == "migrate":
        return _migrate(args)
    if args.command == "inventory":
        return _inventory(args)

    try:
        snapshot = load_snapshot(Path(args.project).resolve())
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"无法读取工程：{error}", file=sys.stderr)
        return 2

    options = CompileOptions()
    if args.command == "check":
        result = check_project(snapshot, options)
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": result.ok,
                        "input_fingerprint": result.input_fingerprint,
                        "semantic_hash": result.semantic_hash,
                        "request_hash": result.request_hash,
                        "task_order": result.plan["task_order"] if result.plan else None,
                        "diagnostics": [_diagnostic(item) for item in result.diagnostics],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif not result.ok:
            _report(result.diagnostics)
        else:
            print(f"OK input_fingerprint={result.input_fingerprint}")
        return 0 if result.ok else 1

    result = compile_project(snapshot, options)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": result.ok,
                    "artifacts": [{"name": item.name, "sha256": item.sha256} for item in result.artifacts],
                    "diagnostics": [_diagnostic(item) for item in result.diagnostics],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif not result.ok:
        _report(result.diagnostics)
    else:
        print(f"OK artifacts={len(result.artifacts)}")
        for item in result.artifacts:
            print(f"{item.sha256}  {item.name}")
    return 0 if result.ok else 1


def _migrate(args) -> int:
    context = None
    if bool(args.context_type) != bool(args.context_header):
        print("--context-type 与 --context-header 必须同时提供", file=sys.stderr)
        return 2
    if args.context_accessor and not args.context_type:
        print("--context-accessor 需要同时提供 --context-type/--context-header", file=sys.stderr)
        return 2
    if args.context_type:
        context = {
            "c_type": args.context_type,
            "header": args.context_header,
        }
        if args.context_accessor:
            context["accessor"] = args.context_accessor
    defines, error = _parse_defines(args.define)
    if error is not None:
        print(error, file=sys.stderr)
        return 2
    if args.apply:
        if not args.token or not args.operation_id:
            print("--apply 需要 --token 与 --operation-id", file=sys.stderr)
            return 2
        try:
            applied = apply_migration(
                Path(args.project),
                token=args.token,
                operation_id=args.operation_id,
                context=context,
                defines=defines,
            )
        except MigrationInputError as error:
            print(f"无法读取工程：{error}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(applied.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(f"迁移 apply {applied.project}")
            print(
                f"  status={applied.status}  operation_id={applied.operation_id}  "
                f"check_ok={_yes(applied.check_ok)}"
            )
            if applied.backup:
                print(f"  backup={applied.backup}")
            for item in applied.files:
                print(f"  {item['sha256']}  {item['path']}")
            if not applied.ok:
                _report(applied.diagnostics)
        return applied.exit_code
    try:
        report = plan_migration(Path(args.project), context=context, defines=defines)
    except MigrationInputError as error:
        print(f"无法读取工程：{error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"迁移预检 {report.project}")
        print(
            f"  version {report.source_version} → 2  changed={_yes(report.changed)}  "
            f"ready={_yes(report.ready)}"
        )
        print(
            f"  components {report.counts.get('components_in')}→{report.counts.get('components_out')}，"
            f"links {report.counts.get('links_in')}→{report.counts.get('links_out')}，"
            f"types={report.counts.get('types')}，blockers={len(report.blockers)}，"
            f"warnings={len(report.warnings)}"
        )
        _report(report.diagnostics)
    return 0 if report.ready else 1


def _inventory(args) -> int:
    try:
        data = scan_inventory(Path(args.root))
    except MigrationInputError as error:
        print(f"无法盘点：{error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(f"工程盘点 {data['root']}")
    for item in data["blueprints"]:
        if item.get("ready") and item.get("empty"):
            status = "READY(empty)"
        elif item.get("ready"):
            status = "READY"
        else:
            status = f"BLOCKED({item.get('blockers', 0)})"
        caps = item.get("capabilities", {})
        legacy = caps.get("legacy_fields") or {}
        legacy_text = ",".join(f"{key}={value}" for key, value in sorted(legacy.items())) or "-"
        print(
            f"  [{item['kind']}] {item['path']}  "
            f"modules={caps.get('modules', 0)} tasks={caps.get('tick_tasks', 0) + caps.get('init_tasks', 0)} "
            f"topics={caps.get('topics', 0)} record_topics={caps.get('record_topics', 0)} "
            f"context?={caps.get('context_candidates', 0)} empty_bind={caps.get('empty_bindings', 0)} "
            f"legacy={legacy_text}  -> {status}"
        )
        reasons = item.get("blocker_reasons") or {}
        if reasons:
            print("      " + "，".join(f"{key}×{value}" for key, value in sorted(reasons.items())))
    for item in data["cli_projects"]:
        print(f"  [cli-project] {item['path']}  （efw.project.json，非蓝图模型）")
    totals = data["totals"]
    print(
        f"汇总：蓝图 {totals['blueprints']} 个（v1={totals['version_1']}，v2={totals['version_2']}，"
        f"非法={totals['invalid']}），就绪 {totals['ready']} 个，blockers {totals['blockers']} 个，"
        f"CLI 工程 {totals['cli_projects']} 个"
    )
    return 0


def _parse_defines(values: list[str]) -> tuple[tuple[tuple[str, str], ...], str | None]:
    result: list[tuple[str, str]] = []
    for raw in values:
        name, sep, value = raw.partition("=")
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            return (), f"无效宏定义：{raw}（需要 NAME 或 NAME=VALUE）"
        result.append((name, value.strip() if sep else "1"))
    return tuple(result), None


def _yes(value: object) -> str:
    return "yes" if value else "no"


if __name__ == "__main__":
    raise SystemExit(main())
