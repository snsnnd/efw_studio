"""蓝图 v2 命令行：check / generate（M2 只读预览，不写盘）。

用法：
    python -m efw_studio.cli check <project>
    python -m efw_studio.cli generate <project> [--json]

退出码：0 通过，1 存在 error 诊断，2 输入/IO 错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from efw_studio.compiler.api import CompileOptions, ProjectSnapshot
from efw_studio.compiler.canonical import digest
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.compiler.registry import load_registry
from efw_studio.source.c_provider import collect_facts
from efw_studio.source.snapshot import build_index, read_source_files

SOURCE_SUFFIXES = {".c", ".h"}


def _source_paths(root: Path, model: dict) -> list[str]:
    paths: list[str] = []
    for component in model.get("components") or ():
        if not isinstance(component, dict) or component.get("type") != "module":
            continue
        source_dir = component.get("source_dir")
        if not isinstance(source_dir, str):
            continue
        directory = root / source_dir
        if not directory.is_dir():
            continue
        for item in sorted(directory.rglob("*")):
            if item.is_file() and item.suffix in SOURCE_SUFFIXES:
                paths.append(item.relative_to(root).as_posix())
    return sorted(set(paths))


def load_snapshot(project: Path) -> ProjectSnapshot:
    model_path = project / "efw.json"
    model = json.loads(model_path.read_text(encoding="utf-8"))
    if not isinstance(model, dict):
        raise ValueError("efw.json 顶层必须是对象")
    files, _ = read_source_files(project, _source_paths(project, model))
    facts = collect_facts(files)
    build_hash = digest([{"path": item.path, "sha256": item.sha256} for item in files])
    index = build_index(files, facts, build_hash)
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
        print(f"{item.code} {item.message} [{item.location.file}{pointer}]", file=sys.stderr)
        if item.hint:
            print(f"  hint: {item.hint}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="efw", description="蓝图 v2 检查与生成（只读预览）")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "generate"):
        command = subparsers.add_parser(name)
        command.add_argument("project", help="包含 efw.json 的工程目录")
        command.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = parser.parse_args(argv)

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


if __name__ == "__main__":
    raise SystemExit(main())
