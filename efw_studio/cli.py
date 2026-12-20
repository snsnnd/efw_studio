"""EFW Studio CLI：把 Service/compiler 能力暴露给 agent 和自动化流程。

入口（源码仓库中）：
    uv run python -m efw_studio.cli <command> ...

核心闭环：
    init → info → blueprint/check → generate --commit → doctor → build → run → export

CLI 与可视化共享同一套 Python Service、v2 compiler、registry、revision 和生成事务；
不要直接修改 generated/，它由 generate --commit 管理。
"""
from __future__ import annotations

import argparse
import json
import queue
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from efw_studio.build import doctor as build_doctor, efw_root
from efw_studio.compiler.api import CompileOptions
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.fsutil import ServiceError
from efw_studio.project import (
    create_project,
    ensure_directory,
    import_stm32_project,
    open_project,
    project_root,
    read_file,
    search,
)
from efw_studio.project_session import load_snapshot
from efw_studio.protocol import METHODS
from efw_studio.platform import resolve_backend, resolve_target
from efw_studio.service import Service
from efw_studio.studio import components as studio_components
from efw_studio.studio import v2 as studio_v2
from efw_studio.studio import v2_generate


GUIDE_PATH = Path(__file__).resolve().parents[1] / "docs" / "CLI_GUIDE.md"


def _diagnostic(item: Any) -> dict:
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
        "link_id": item.location.link_id,
        "port": item.location.port,
        "line": item.location.line,
        "col": item.location.col,
        "subject": item.subject,
    }


def _report(diagnostics: list[Any] | tuple[Any, ...]) -> None:
    for item in diagnostics:
        if isinstance(item, dict):
            print(
                f"{item.get('code') or 'BUILD'} [{item.get('level', 'error')}] "
                f"{item.get('message', '')} [{item.get('file', '')}]",
                file=sys.stderr,
            )
            if item.get("hint"):
                print(f"  hint: {item['hint']}", file=sys.stderr)
            continue
        pointer = f"#{item.location.json_pointer}" if item.location.json_pointer else ""
        level = "warn" if item.level == "warn" else "error"
        print(f"{item.code} [{level}] {item.message} [{item.location.file}{pointer}]", file=sys.stderr)
        if item.hint:
            print(f"  hint: {item.hint}", file=sys.stderr)


def _json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _read_json(path: str) -> object:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _root(path: str) -> Path:
    root = Path(path).expanduser().resolve()
    if root.is_file() and root.name == "efw.json":
        root = root.parent
    return root


def _project_name(path: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    return Path(path).expanduser().name.lower().replace("-", "_")


def _init(args: argparse.Namespace) -> int:
    result = create_project(args.project, _project_name(args.project, args.name))
    if args.json:
        _json({"ok": True, "path": result["path"], "name": result["name"], "files": result["files"]})
    else:
        print(f"已创建项目：{result['path']}")
        print("下一步：efw info <project>，编辑蓝图后执行 check → generate --commit → doctor → build → run")
    return 0


def _info(args: argparse.Namespace) -> int:
    result = open_project(str(_root(args.project)))
    if args.json:
        _json(result)
        return 0
    model = result.get("model") or {}
    platform = model.get("platform") if isinstance(model, dict) else {}
    print(f"项目：{result.get('name')}\n路径：{result.get('path')}")
    print(f"模型：v{model.get('version')} · 平台={platform.get('kind', 'host') if isinstance(platform, dict) else 'host'}")
    print(f"组件：{len(model.get('components', []))} · 连线：{len(model.get('links', []))}")
    print(f"源码：{len(result.get('files', []))} 个文件 · 函数：{len(result.get('functions', []))} 个")
    print(f"生成物：{len(result.get('generated', []))} 个 · revision={result.get('revision')}")
    if result.get("index", {}).get("fresh") is False:
        print(f"源码索引：刷新中（{len(result['index'].get('pending', []))} 个文件待处理）")
    return 0


def _capabilities(args: argparse.Namespace) -> int:
    result = dict(Service().dispatch("service.capabilities", {}))
    result["methods"] = list(METHODS)
    result["service_methods"] = list(METHODS)
    if args.json:
        _json(result)
    else:
        print(f"API v{result.get('api_version')} project_versions={result.get('project_versions')}")
        for method in result.get("methods", []):
            print(method)
    return 0


def _target_command(args: argparse.Namespace) -> int:
    service = Service()
    if args.target_command == "list":
        result = service.dispatch("target.profiles", {})
    elif args.target_command == "show":
        result = service.dispatch("target.profiles", {})
        profiles = result.get("profiles", []) if isinstance(result, dict) else []
        result = next((item for item in profiles if item.get("id") == args.profile), None)
        if result is None:
            raise ServiceError("NOT_FOUND", f"未知目标 profile：{args.profile}")
    elif args.target_command == "capabilities":
        result = service.dispatch("target.capabilities", {"path": str(_root(args.project))})
    elif args.target_command == "inspect":
        result = service.dispatch("target.inspect", {"path": str(_root(args.project))})
    elif args.target_command == "flash-plan":
        params = {"path": str(_root(args.project)), "allow_unmanifested": bool(args.allow_unmanifested), "reason": args.reason or ""}
        if args.artifact:
            params["artifact"] = args.artifact
        result = service.dispatch("target.flash.plan", params)
    elif args.target_command == "flash":
        params = {
            "path": str(_root(args.project)),
            "allow_destructive": bool(args.allow_destructive),
            "reason": args.reason or "",
            "allow_unmanifested": bool(args.allow_unmanifested),
        }
        if args.artifact:
            params["artifact"] = args.artifact
        result = service.dispatch("target.flash", params)
    elif args.target_command == "debug-plan":
        params = {"path": str(_root(args.project))}
        if args.artifact:
            params["artifact"] = args.artifact
        result = service.dispatch("target.debug.plan", params)
    else:
        raise ServiceError("BAD_PARAMS", f"未知 target 操作：{args.target_command}")
    if args.json:
        _json(result)
    elif args.target_command == "list":
        for item in result.get("profiles", []):
            print(f"{item['id']}  kind={item['kind']}  build={item['build_provider']}")
    elif args.target_command == "show":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.target_command in {"capabilities", "inspect", "flash-plan", "flash", "debug-plan"}:
        return 0 if result.get("ok") else 1
    return 0
def _project_command(args: argparse.Namespace) -> int:
    if args.project_command == "open":
        result = open_project(str(_root(args.project)))
    elif args.project_command == "import":
        result = import_stm32_project(args.path)
    else:
        result = ensure_directory(str(_root(args.project)), args.name)
    if args.json:
        _json(result)
    elif args.project_command == "ensure-dir":
        print(f"OK directory={result['name']}")
    else:
        print(f"OK {args.project_command} path={result.get('path', result.get('project'))}")
    return 0


def _source(args: argparse.Namespace) -> int:
    result = open_project(str(_root(args.project)))
    if args.source_command == "list":
        payload = {"files": result.get("files", []), "directories": result.get("directories", [])}
    else:
        payload = ensure_directory(str(_root(args.project)), args.name)
    if args.json:
        _json(payload)
    elif args.source_command == "list":
        for directory in payload["directories"]:
            print(f"[dir]  {directory}")
        for name in payload["files"]:
            print(f"[file] {name}")
    else:
        print(f"OK directory={payload['name']}")
    return 0


def _blueprint_check(args: argparse.Namespace) -> int:
    result = studio_v2.blueprint_check(str(_root(args.project)))
    if args.json:
        _json(result)
    elif not result.get("ok"):
        _report(result.get("diagnostics", []))
    else:
        print(f"OK input_fingerprint={result.get('input_fingerprint')}")
    return 0 if result.get("ok") else 1


def _blueprint_resolve(args: argparse.Namespace) -> int:
    project = str(_root(args.project))
    model = _read_json(args.model) if args.model else open_project(project)["model"]
    result = studio_v2.blueprint_resolve(project, model)
    _json(result)
    return 0 if not any(item.get("level") == "error" for item in result.get("issues", [])) else 1


def _connection_check(args: argparse.Namespace) -> int:
    project = str(_root(args.project))
    model = _read_json(args.model) if args.model else None
    result = studio_v2.connection_check(
        project, args.from_node, args.from_port, args.to_node, args.to_port,
        channel=args.channel, model=model, id=args.id,
    )
    _json(result) if args.json else _json(result)
    return 0 if result.get("ok") else 1


def _blueprint_apply(args: argparse.Namespace) -> int:
    project = str(_root(args.project))
    opened = open_project(project)
    patch = _read_json(args.patch_file)
    operations = patch.get("operations") if isinstance(patch, dict) else patch
    revisions = {
        "model": args.model_rev or opened["revision"],
    }
    if args.layout_rev is not None or operations_require_layout(operations):
        revisions["layout"] = args.layout_rev if args.layout_rev is not None else opened.get("layout_revision", "")
    result = studio_v2.blueprint_apply(
        project,
        args.operation_id or f"cli-apply-{uuid.uuid4().hex[:16]}",
        operations,
        revisions,
    )
    if args.json:
        _json(result)
    else:
        print(f"OK applied={len(result.get('applied', []))} removed={len(result.get('removed', []))} operation_id={result['operation_id']}")
    return 0


def operations_require_layout(operations: object) -> bool:
    if not isinstance(operations, list):
        return False
    return any(isinstance(item, dict) and item.get("op") in {"move_node", "insert_component", "remove_component"} for item in operations)


def _check(args: argparse.Namespace) -> int:
    snapshot = load_snapshot(_root(args.project))
    result = check_project(snapshot, CompileOptions())
    payload = {
        "ok": result.ok,
        "input_fingerprint": result.input_fingerprint,
        "semantic_hash": result.semantic_hash,
        "request_hash": result.request_hash,
        "task_order": result.plan["task_order"] if result.plan else None,
        "diagnostics": [_diagnostic(item) for item in result.diagnostics],
    }
    if args.json:
        _json(payload)
    elif not result.ok:
        _report(result.diagnostics)
    else:
        print(f"OK input_fingerprint={result.input_fingerprint}")
        if result.plan:
            print(f"task_order={result.plan.get('task_order', [])}")
    return 0 if result.ok else 1


def _generate(args: argparse.Namespace) -> int:
    project = str(_root(args.project))
    if args.commit:
        result = v2_generate.preview(project)
        if not result["ok"]:
            if args.json:
                _json(result)
            else:
                _report(result.get("diagnostics", []))
            return 1
        operation_id = args.operation_id or f"cli-{uuid.uuid4().hex[:16]}"
        token = args.token or str(result["token"])
        committed = v2_generate.commit(project, token, operation_id)
        if args.json:
            _json(committed)
        else:
            print(f"OK committed={len(committed.get('files', []))} operation_id={operation_id}")
            for item in committed.get("files", []):
                print(f"{item['sha256']}  {item['name']}")
        return 0

    if args.preview:
        result = v2_generate.preview(project)
        if args.json:
            _json(result)
        elif not result["ok"]:
            _report(result.get("diagnostics", []))
        else:
            print(f"OK preview token={result['token']} files={len(result.get('files', []))}")
            for item in result.get("files", []):
                print(f"{item['sha256']}  {item['name']}")
        return 0 if result.get("ok") else 1

    result = compile_project(load_snapshot(_root(args.project)), CompileOptions())
    payload = {
        "ok": result.ok,
        "artifacts": [{"name": item.name, "sha256": item.sha256} for item in result.artifacts],
        "diagnostics": [_diagnostic(item) for item in result.diagnostics],
    }
    if args.json:
        _json(payload)
    elif not result.ok:
        _report(result.diagnostics)
    else:
        print(f"OK artifacts={len(result.artifacts)}")
        for item in result.artifacts:
            print(f"{item.sha256}  {item.name}")
    return 0 if result.ok else 1


def _doctor(args: argparse.Namespace) -> int:
    result = build_doctor(str(_root(args.project)))
    if args.json:
        _json(result)
    else:
        for check in result.get("checks", []):
            status = check.get("status", "info")
            print(f"[{status}] {check.get('message', '')}")
            if status in {"error", "warning"} and check.get("hint"):
                print(f"  hint: {check['hint']}")
    return 0 if result.get("ok") else 1


def _wait_build(project: Path, *, stream: bool, timeout: float) -> dict:
    events: queue.Queue[dict] = queue.Queue()
    service = Service(events.put)
    started = service.build_run(str(project))
    session = started["session"]
    collected: list[dict] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            event = events.get(timeout=min(1.0, max(0.05, deadline - time.monotonic())))
        except queue.Empty:
            continue
        if event.get("session") != session:
            continue
        collected.append(event)
        if stream and event.get("event") == "build.log":
            print(event.get("text", ""))
        if event.get("event") == "build.done":
            return {"start": started, "events": collected, "done": event}
    raise ServiceError("TIMEOUT", f"构建超过 {timeout:g} 秒仍未结束：session={session}")


def _build(args: argparse.Namespace) -> int:
    result = _wait_build(_root(args.project), stream=not args.json, timeout=args.timeout)
    if args.json:
        _json(result)
    done = result["done"]
    if not done.get("ok"):
        if not args.json:
            _report(done.get("diagnostics", []))
        return 1
    if not args.json:
        print(f"OK build session={done.get('session')} duration_ms={done.get('duration_ms')}")
    return 0


def _run(args: argparse.Namespace) -> int:
    root = _root(args.project)
    try:
        model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ServiceError("BAD_MODEL", f"efw.json 无法读取：{error}") from error
    if not isinstance(model, dict):
        raise ServiceError("BAD_MODEL", "efw.json 顶层必须是对象")
    resolution = resolve_target(model)
    backend = resolve_backend(model)
    if not resolution.ok or backend is None:
        raise ServiceError("UNSUPPORTED", resolution.reason or "目标 Backend 未注册")
    kind = backend.profile.kind
    if not backend.supports("run") or backend.build is None:
        payload = {
            "ok": False,
            "operation": "run",
            "target": kind,
            "backend": backend.backend_id,
            "status": "unsupported",
            "reason": "target-runner-unavailable",
            "message": "当前目标没有 Studio run Provider；请使用该目标的外部构建/烧录/调试工作流",
        }
        if args.json:
            _json(payload)
        else:
            print(payload["message"], file=sys.stderr)
        return 1
    if not args.no_build:
        result = _wait_build(root, stream=not args.json, timeout=args.build_timeout)
        if not result["done"].get("ok"):
            if args.json:
                _json(result)
            else:
                _report(result["done"].get("diagnostics", []))
            return 1
    plan = backend.build.plan(root, model, efw_root())
    artifact = next((item for item in plan.artifacts if item.kind == "executable"), None)
    if artifact is None:
        raise ServiceError("NOT_FOUND", f"目标 Backend 未声明可运行 executable：{backend.backend_id}")
    executable = next((root / path for path in artifact.paths if (root / path).is_file()), None)
    if executable is None:
        raise ServiceError("NOT_FOUND", f"未找到 Backend 声明的可执行文件：{', '.join(artifact.paths)}；请先成功构建")
    try:
        completed = subprocess.run(
            [str(executable)], cwd=root, capture_output=True, text=True,
            timeout=args.timeout, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ServiceError("TIMEOUT", f"运行超过 {args.timeout:g} 秒：{executable}") from error
    payload = {
        "ok": completed.returncode == 0,
        "operation": "run",
        "target": kind,
        "backend": backend.backend_id,
        "status": "completed",
        "executable": str(executable),
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }
    if args.json:
        _json(payload)
    else:
        if completed.stdout:
            print(completed.stdout, end="")
        if completed.stderr:
            print(completed.stderr, end="", file=sys.stderr)
        print(f"run exit={completed.returncode}")
    return completed.returncode


def _export(args: argparse.Namespace) -> int:
    root = _root(args.project)
    model = json.loads((root / "efw.json").read_text(encoding="utf-8"))
    if not isinstance(model, dict):
        raise ServiceError("BAD_MODEL", "efw.json 顶层必须是对象")
    resolution = resolve_target(model)
    backend = resolve_backend(model)
    if not resolution.ok or backend is None:
        raise ServiceError("UNSUPPORTED", resolution.reason or "目标 Backend 未注册")
    target_kind = backend.profile.kind
    aliases = {"host": "host_cmake", "keil": "keil"}
    if args.target != "auto" and backend.backend_id != aliases.get(args.target, args.target):
        raise ServiceError("UNSUPPORTED", f"项目 Backend 是 {backend.backend_id}，不能导出为 {args.target}")
    check = build_doctor(str(root))
    if not check.get("ok"):
        raise ServiceError("STALE_GENERATED", "doctor 未通过，不能导出；请先修复体检错误")
    output = Path(args.output).expanduser().resolve() if args.output else root.parent / f"{root.name}-{target_kind}.zip"
    if output.exists() and not args.force:
        raise ServiceError("CONFLICT", f"导出文件已存在：{output}；使用 --force 覆盖")
    output.parent.mkdir(parents=True, exist_ok=True)
    fixed = ["efw.json", "layout.json", "efw.lock"]
    files: list[Path] = [root / name for name in fixed if (root / name).is_file()]
    for directory in ("src", "board", "generated", ".efw/components", ".efw/generations"):
        base = root / directory
        if base.is_dir():
            files.extend(item for item in sorted(base.rglob("*")) if item.is_file())
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in files:
            if item.resolve() == output:
                continue
            archive.write(item, item.relative_to(root).as_posix())
    payload = {"ok": True, "target": target_kind, "backend": backend.backend_id, "output": str(output), "files": len(files)}
    if args.json:
        _json(payload)
    else:
        print(f"OK export={output} files={len(files)} target={target_kind}")
    return 0


def _operation(args: argparse.Namespace) -> int:
    root = _root(args.project)
    if args.operation_command == "list":
        result = v2_generate.list_operations(root)
    else:
        operation_id = args.operation_id or args.operation_id_option
        if not operation_id:
            raise ServiceError("BAD_PARAMS", "operation get 需要 operation-id（位置参数或 --id）")
        result = v2_generate.get_operation(root, operation_id)
        if result is None:
            raise ServiceError("NOT_FOUND", f"操作不存在：{operation_id}")
    if args.json:
        _json(result)
    elif isinstance(result, list):
        for item in result:
            print(f"{item.get('operation_id')}  {item.get('applied_at')}  files={len(item.get('files', []))}")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _file(args: argparse.Namespace) -> int:
    project = str(_root(args.project))
    if args.file_command == "read":
        result = read_file(project, args.name)
        if args.json:
            _json(result)
        else:
            print(result["content"], end="")
            print(f"\n# revision={result['revision']}", file=sys.stderr)
        return 0
    content = sys.stdin.read() if args.stdin else (Path(args.input).read_text(encoding="utf-8") if args.input else args.content)
    result = Service().dispatch("file.write", {"path": project, "name": args.name, "content": content, "rev": args.rev})
    _json(result) if args.json else print(f"OK {result['name']} revision={result['revision']}")
    return 0


def _component(args: argparse.Namespace) -> int:
    project = str(_root(args.project))
    if args.component_command == "list":
        result = studio_components.catalog(project)
    elif args.component_command == "save":
        descriptor = json.loads(sys.stdin.read()) if args.stdin else _read_json(args.descriptor)
        result = studio_components.save(project, descriptor)
    elif args.component_command == "check":
        descriptor = json.loads(sys.stdin.read()) if args.stdin else _read_json(args.descriptor)
        result = studio_components.check(project, descriptor)
    else:
        result = studio_components.delete(project, args.id)
    if args.json:
        _json(result)
    elif args.component_command == "list":
        for item in result.get("components", []):
            print(f"{item['id']}\t{item.get('role')}\t{item.get('label')}\t{'builtin' if item.get('builtin') else 'project'}")
    elif args.component_command == "check":
        if result.get("ok"):
            print(f"OK status={result.get('status')}")
        else:
            _report(result.get("diagnostics", []))
    else:
        print(f"OK {args.component_command}")
    if args.component_command == "check":
        return 0 if result.get("ok") else 1
    return 0


def _blueprint(args: argparse.Namespace) -> int:
    project = str(_root(args.project))
    if args.blueprint_command == "resolve":
        return _blueprint_resolve(args)
    if args.blueprint_command == "connection-check":
        return _connection_check(args)
    if args.blueprint_command == "apply":
        return _blueprint_apply(args)
    if args.blueprint_command == "check":
        return _blueprint_check(args)
    if args.blueprint_command == "show":
        opened = open_project(project)
        if args.layout:
            result = opened["layout"]
        elif args.resolved:
            result = studio_v2.blueprint_resolve(project, opened["model"])
        else:
            result = opened["model"]
        _json(result)
        return 0
    opened = open_project(project)
    model = _read_json(args.model)
    layout = _read_json(args.layout) if args.layout else None
    revisions = {"model": args.model_rev or opened["revision"]}
    if layout is not None:
        revisions["layout"] = args.layout_rev or opened.get("layout_revision", "")
    result = studio_v2.blueprint_save(
        project, args.operation_id or f"cli-save-{uuid.uuid4().hex[:16]}", model, revisions, layout,
    )
    _json(result) if args.json else print(f"OK saved operation_id={result['operation_id']}")
    return 0


def _search(args: argparse.Namespace) -> int:
    result = search(str(_root(args.project)), args.query, regex=args.regex, case_sensitive=args.case_sensitive)
    if args.json:
        _json(result)
    else:
        for file in result.get("files", []):
            for match in file.get("matches", []):
                print(f"{file['name']}:{match['line']}:{match['col']}: {match['text']}")
        print(f"{result['total']} matches" + (" (truncated)" if result.get("truncated") else ""), file=sys.stderr)
    return 0


def _rpc(args: argparse.Namespace) -> int:
    params = _read_json(args.params_file) if args.params_file else json.loads(args.params)
    if not isinstance(params, dict):
        raise ServiceError("BAD_PARAMS", "RPC params 必须是 JSON 对象")
    result = Service().dispatch(args.method, params)
    _json(result)
    return 0


def _guide(_: argparse.Namespace) -> int:
    try:
        print(GUIDE_PATH.read_text(encoding="utf-8"))
    except OSError:
        print("请阅读 docs/CLI_GUIDE.md；标准闭环是 init → info → check → generate --commit → doctor → build → run → export。")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="efw", description="EFW Studio CLI：蓝图、生成、构建、运行和交付")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="创建 v2 Host 项目")
    init.add_argument("project")
    init.add_argument("--name")
    init.add_argument("--json", action="store_true")

    info = commands.add_parser("info", help="查看项目模型、源码和能力事实")
    info.add_argument("project")
    info.add_argument("--json", action="store_true")

    capabilities = commands.add_parser("capabilities", help="查看 Service/compiler 能力清单")
    capabilities.add_argument("--json", action="store_true")

    target = commands.add_parser("target", help="查看目标平台、工具链和 Provider 能力")
    target_sub = target.add_subparsers(dest="target_command", required=True)
    target_list = target_sub.add_parser("list")
    target_list.add_argument("--json", action="store_true")
    target_show = target_sub.add_parser("show")
    target_show.add_argument("profile")
    target_show.add_argument("--json", action="store_true")
    target_capabilities = target_sub.add_parser("capabilities")
    target_capabilities.add_argument("project")
    target_capabilities.add_argument("--json", action="store_true")
    target_inspect = target_sub.add_parser("inspect")
    target_inspect.add_argument("project")
    target_inspect.add_argument("--json", action="store_true")
    target_flash_plan = target_sub.add_parser("flash-plan")
    target_flash_plan.add_argument("project")
    target_flash_plan.add_argument("--artifact")
    target_flash_plan.add_argument("--allow-unmanifested", action="store_true", help="明确允许 candidate 镜像进入计划；不会修改 release manifest")
    target_flash_plan.add_argument("--reason")
    target_flash_plan.add_argument("--json", action="store_true")
    target_flash = target_sub.add_parser("flash")
    target_flash.add_argument("project")
    target_flash.add_argument("--artifact")
    target_flash.add_argument("--allow-destructive", action="store_true")
    target_flash.add_argument("--reason")
    target_flash.add_argument("--allow-unmanifested", action="store_true", help="明确允许 candidate 镜像烧录；不会修改 release manifest")
    target_flash.add_argument("--json", action="store_true")
    target_debug_plan = target_sub.add_parser("debug-plan")
    target_debug_plan.add_argument("project")
    target_debug_plan.add_argument("--artifact")
    target_debug_plan.add_argument("--json", action="store_true")

    project = commands.add_parser("project", help="打开、导入或准备项目")
    project_sub = project.add_subparsers(dest="project_command", required=True)
    project_open = project_sub.add_parser("open")
    project_open.add_argument("project")
    project_open.add_argument("--json", action="store_true")
    project_import = project_sub.add_parser("import")
    project_import.add_argument("path")
    project_import.add_argument("--json", action="store_true")
    project_dir = project_sub.add_parser("ensure-dir")
    project_dir.add_argument("project")
    project_dir.add_argument("name")
    project_dir.add_argument("--json", action="store_true")

    source = commands.add_parser("source", help="列出源码并创建源码目录")
    source_sub = source.add_subparsers(dest="source_command", required=True)
    source_list = source_sub.add_parser("list")
    source_list.add_argument("project")
    source_list.add_argument("--json", action="store_true")
    source_mkdir = source_sub.add_parser("mkdir")
    source_mkdir.add_argument("project")
    source_mkdir.add_argument("name")
    source_mkdir.add_argument("--json", action="store_true")
    for name in ("check", "generate", "doctor"):
        command = commands.add_parser(name)
        command.add_argument("project")
        command.add_argument("--json", action="store_true")
        if name == "generate":
            mode = command.add_mutually_exclusive_group()
            mode.add_argument("--preview", action="store_true", help="只生成预览（默认）")
            mode.add_argument("--commit", action="store_true", help="提交生成物并更新 efw.lock")
            command.add_argument("--token", help="预览返回的 token；当前提交会重新验证输入指纹")
            command.add_argument("--operation-id")

    build = commands.add_parser("build", help="保存后的 Host CMake 构建")
    build.add_argument("project")
    build.add_argument("--timeout", type=float, default=600)
    build.add_argument("--json", action="store_true")

    run = commands.add_parser("run", help="构建并运行 Host 可执行文件")
    run.add_argument("project")
    run.add_argument("--no-build", action="store_true")
    run.add_argument("--build-timeout", type=float, default=600)
    run.add_argument("--timeout", type=float, default=30)
    run.add_argument("--json", action="store_true")

    export = commands.add_parser("export", help="导出经过 doctor 校验的工程包")
    export.add_argument("project")
    export.add_argument("--output")
    export.add_argument("--target", "--format", dest="target", choices=("auto", "host", "keil"), default="auto")
    export.add_argument("--force", action="store_true")
    export.add_argument("--json", action="store_true")

    search_parser = commands.add_parser("search", help="搜索 efw.json 和工程源码")
    search_parser.add_argument("project")
    search_parser.add_argument("query")
    search_parser.add_argument("--regex", action="store_true")
    search_parser.add_argument("--case-sensitive", action="store_true")
    search_parser.add_argument("--json", action="store_true")

    file = commands.add_parser("file", help="读写 src/board 源码")
    file_sub = file.add_subparsers(dest="file_command", required=True)
    file_read = file_sub.add_parser("read")
    file_read.add_argument("project")
    file_read.add_argument("name")
    file_read.add_argument("--json", action="store_true")
    file_write = file_sub.add_parser("write")
    file_write.add_argument("project")
    file_write.add_argument("name")
    source = file_write.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", "--content-file", dest="input")
    source.add_argument("--content")
    source.add_argument("--stdin", action="store_true")
    file_write.add_argument("--rev", required=True)
    file_write.add_argument("--json", action="store_true")

    component = commands.add_parser("component", help="查看或管理工程级组件描述")
    component_sub = component.add_subparsers(dest="component_command", required=True)
    for action in ("list", "check", "save", "delete"):
        item = component_sub.add_parser(action)
        item.add_argument("project")
        item.add_argument("--json", action="store_true")
        if action in ("check", "save"):
            descriptor = item.add_mutually_exclusive_group(required=True)
            descriptor.add_argument("--descriptor", "--descriptor-file", dest="descriptor")
            descriptor.add_argument("--stdin", action="store_true")
        elif action == "delete":
            item.add_argument("id")

    blueprint = commands.add_parser("blueprint", help="查看、保存和检查 v2 蓝图")
    blueprint_sub = blueprint.add_subparsers(dest="blueprint_command", required=True)
    show = blueprint_sub.add_parser("show")
    show.add_argument("project")
    show.add_argument("--resolved", action="store_true")
    show.add_argument("--layout", action="store_true")
    show.add_argument("--json", action="store_true")
    bp_check = blueprint_sub.add_parser("check")
    bp_check.add_argument("project")
    bp_check.add_argument("--json", action="store_true")
    resolve = blueprint_sub.add_parser("resolve")
    resolve.add_argument("project")
    resolve.add_argument("--model", "--model-file", dest="model")
    resolve.add_argument("--json", action="store_true")
    connection = blueprint_sub.add_parser("connection-check")
    connection.add_argument("project")
    connection.add_argument("--from-node", required=True)
    connection.add_argument("--from-port", required=True)
    connection.add_argument("--to-node", required=True)
    connection.add_argument("--to-port", required=True)
    connection.add_argument("--channel", choices=("event", "data"))
    connection.add_argument("--id")
    connection.add_argument("--model")
    connection.add_argument("--json", action="store_true")
    apply = blueprint_sub.add_parser("apply")
    apply.add_argument("project")
    apply.add_argument("--patch-file", required=True)
    apply.add_argument("--operation-id")
    apply.add_argument("--model-rev")
    apply.add_argument("--layout-rev")
    apply.add_argument("--json", action="store_true")

    save = blueprint_sub.add_parser("save")
    save.add_argument("project")
    save.add_argument("--model", "--model-file", dest="model", required=True)
    save.add_argument("--layout", "--layout-file", dest="layout")
    save.add_argument("--model-rev")
    save.add_argument("--layout-rev")
    save.add_argument("--operation-id")
    save.add_argument("--json", action="store_true")

    operation = commands.add_parser("operation", help="查询生成提交记录")
    operation_sub = operation.add_subparsers(dest="operation_command", required=True)
    op_list = operation_sub.add_parser("list")
    op_list.add_argument("project")
    op_list.add_argument("--json", action="store_true")
    op_get = operation_sub.add_parser("get")
    op_get.add_argument("project")
    op_get.add_argument("operation_id", nargs="?")
    op_get.add_argument("--id", dest="operation_id_option")
    op_get.add_argument("--json", action="store_true")

    rpc = commands.add_parser("rpc", help="直接调用任意 Service 方法")
    rpc.add_argument("method")
    params = rpc.add_mutually_exclusive_group()
    params.add_argument("--params", default="{}")
    params.add_argument("--params-file")

    commands.add_parser("guide", help="打印陌生 agent 的完整项目开发指南")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init": return _init(args)
        if args.command == "info": return _info(args)
        if args.command == "capabilities": return _capabilities(args)
        if args.command == "target": return _target_command(args)
        if args.command == "project": return _project_command(args)
        if args.command == "source": return _source(args)
        if args.command == "check": return _check(args)
        if args.command == "generate": return _generate(args)
        if args.command == "doctor": return _doctor(args)
        if args.command == "build": return _build(args)
        if args.command == "run": return _run(args)
        if args.command == "export": return _export(args)
        if args.command == "search": return _search(args)
        if args.command == "file": return _file(args)
        if args.command == "component": return _component(args)
        if args.command == "blueprint": return _blueprint(args)
        if args.command == "operation": return _operation(args)
        if args.command == "rpc": return _rpc(args)
        if args.command == "guide": return _guide(args)
        raise ServiceError("BAD_PARAMS", f"未知命令：{args.command}")
    except KeyboardInterrupt:
        print("操作已取消", file=sys.stderr)
        return 130
    except FileNotFoundError as error:
        print(f"无法读取工程：{error}", file=sys.stderr)
        return 2
    except subprocess.SubprocessError as error:
        print(f"子进程执行失败：{error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, json.JSONDecodeError, ServiceError) as error:
        print(f"无法完成操作：{error}", file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - CLI must not leak a traceback into agent output
        print(f"内部错误：{error}；请使用 --json 重试并提交完整错误信息", file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
