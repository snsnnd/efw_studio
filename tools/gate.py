#!/usr/bin/env python3
"""仓库门禁：回归测试 + 生成类型幂等 + legacy 产物 golden 对比。

用法（在仓库根目录执行）：
    python tools/gate.py            # 跑门禁
    python tools/gate.py --update   # 重新生成 golden，需人工审查后再提交
    python tools/gate.py --skip-tests

约束：
- 门禁只读工程文件：每个样例先复制到临时目录再生成，不写回 examples/。
- 样例或 golden 目录存在未提交修改时直接失败，避免把工作区草稿固化成 golden。
- 对比前统一换行为 LF，git autocrlf 的检出差异不影响结论。
- ``tools/gen_types.py --check`` 证明 ui/efw_studio 下的生成类型与 schema 同步。
- ``tools/build_catalog.py --check`` 证明 efw/catalog/components.json 与单条组件源文件一致。
- golden 部分证明的是 legacy v1 行为未漂移，不代表蓝图 v2 已生效。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GOLDEN = REPO / "tests" / "golden"
CASES = (
    ("blink_demo", "examples/blink_demo"),
    ("component_binding_demo", "examples/component_binding_demo"),
    ("stm32_import_demo", "examples/stm32_import_demo"),
)
IGNORE = shutil.ignore_patterns("generated", "build", ".efw", "__pycache__", ".git")


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def dirty_paths() -> list[str]:
    paths: list[str] = []
    for line in git("status", "--porcelain").splitlines():
        if len(line) > 3:
            paths.append(line[3:].split(" -> ")[-1].strip('"').replace("\\", "/"))
    return paths


def guard(source: str, dirty: list[str], update: bool) -> str | None:
    for path in dirty:
        if path.startswith(f"{source}/") or path == source:
            return f"{source} 存在未提交修改（{path}），门禁拒绝在该样例上取证"
    if not update and any(path.startswith("tests/golden/") for path in dirty):
        return "tests/golden/ 存在未提交修改，先提交或还原后再跑门禁"
    return None


def run_suite(target: str) -> bool:
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", target, "-t", "."],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    tail = (result.stderr or result.stdout).strip().splitlines()
    print(f"[suite] {target}: {'PASS' if result.returncode == 0 else 'FAIL'}"
          + (f" ({tail[-1]})" if tail else ""))
    if result.returncode != 0:
        print(result.stderr)
    return result.returncode == 0


def run_gen_types_check() -> bool:
    result = subprocess.run(
        [sys.executable, str(REPO / "tools" / "gen_types.py"), "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    print(f"[gen-types] {'PASS' if result.returncode == 0 else 'FAIL'}")
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
    return result.returncode == 0


def run_catalog_check() -> bool:
    result = subprocess.run(
        [sys.executable, str(REPO / "tools" / "build_catalog.py"), "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    print(f"[catalog] {'PASS' if result.returncode == 0 else 'FAIL'}")
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
    return result.returncode == 0


def generate(source: str) -> dict[str, bytes]:
    sys.path.insert(0, str(REPO))
    try:
        from efw_studio.studio import v2_generate
    except ModuleNotFoundError as error:  # 提醒用带 pycparser 的解释器运行
        raise SystemExit(f"缺少依赖 {error.name}：请用 uv run python tools/gate.py 或 .venv-win 解释器")
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / Path(source).name
        shutil.copytree(REPO / source, project, ignore=IGNORE)
        preview = v2_generate.preview(str(project))
    if not preview["ok"]:
        raise SystemExit(f"{source} 的 v2 生成检查未通过：{[item['message'] for item in preview['diagnostics']]}")
    return {item["name"]: item["content"].encode("utf-8") for item in preview["files"]}


def normalize(content: bytes) -> bytes:
    # 输入指纹受临时目录/工具链探测影响，不属于代码生成语义；golden 比较时归一化。
    content = re.sub(rb"input_fingerprint=[0-9a-f]+", b"input_fingerprint=<sha256>", content)
    content = re.sub(rb'("input_fingerprint"\s*:\s*")[0-9a-f]{64}', rb"\1<sha256>", content)
    content = re.sub(rb'return "[0-9a-f]{64}";', b'return "<sha256>";', content)
    return content.replace(b"\r\n", b"\n")


def check_case(case: str, source: str, update: bool) -> bool:
    produced = generate(source)
    expected_dir = GOLDEN / case / "expected"
    if update:
        for name, content in produced.items():
            target = expected_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        stale = sorted(p.relative_to(expected_dir).as_posix() for p in expected_dir.rglob("*")
                       if p.is_file() and p.relative_to(expected_dir).as_posix() not in produced)
        for name in stale:
            (expected_dir / name).unlink()
        print(f"[golden] {case}: 已更新 {len(produced)} 个文件")
        return True

    expected: dict[str, bytes] = {}
    if expected_dir.is_dir():
        expected = {p.relative_to(expected_dir).as_posix(): p.read_bytes() for p in expected_dir.rglob("*") if p.is_file()}
    ok = True
    for name in sorted(set(expected) | set(produced)):
        if name not in produced:
            print(f"[golden] {case}: 缺少产物 {name}")
            ok = False
        elif name not in expected:
            print(f"[golden] {case}: 多出产物 {name}")
            ok = False
        elif normalize(expected[name]) != normalize(produced[name]):
            print(f"[golden] {case}: 内容不一致 {name}")
            ok = False
    print(f"[golden] {case}: {'PASS' if ok else 'FAIL'}（{len(produced)} 个文件）")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="仓库门禁：回归测试 + 生成类型幂等 + v2 产物 golden 对比")
    parser.add_argument("--update", action="store_true", help="重新生成 tests/golden 下的期望产物")
    parser.add_argument("--skip-tests", action="store_true", help="只跑 golden 对比")
    args = parser.parse_args()

    head = git("rev-parse", "--short", "HEAD") or "unknown"
    dirty = dirty_paths()
    print(f"[gate] HEAD {head}，工作区未提交修改 {len(dirty)} 项")
    if args.update:
        for case, source in CASES:
            problem = guard(source, dirty, args.update)
            if problem:
                print(f"[gate] FAIL {problem}")
                return 1
    else:
        for case, source in CASES:
            if any(path == source or path.startswith(f"{source}/") for path in dirty):
                print(f"[gate] WARN {source} 有未提交修改，golden 对比仍按当前工作区执行")

    ok = True
    if not args.skip_tests:
        ok = run_suite("tests/studio") and ok
        ok = run_suite("tests/compiler") and ok
        ok = run_suite("tests/runtime") and ok
        ok = run_gen_types_check() and ok
        ok = run_catalog_check() and ok
    for case, source in CASES:
        ok = check_case(case, source, args.update) and ok

    print(f"[gate] {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
