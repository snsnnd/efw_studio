"""蓝图 v2 命令行：check / generate（只读预览）。

用法：
    python -m efw_studio.cli check <project>
    python -m efw_studio.cli generate <project> [--json]

退出码：0 通过，1 存在 error 诊断，2 输入/IO/冲突错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from efw_studio.compiler.api import CompileOptions
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.project_session import load_snapshot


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
    parser = argparse.ArgumentParser(prog="efw", description="蓝图 v2 检查与生成预览")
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
