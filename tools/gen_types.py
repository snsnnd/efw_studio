#!/usr/bin/env python3
"""生成蓝图 schema 的 TS / Python 类型（M1）。

用法（在仓库根目录执行）：
    python tools/gen_types.py            # 重新生成 ui/generated 与 efw_studio/generated
    python tools/gen_types.py --check    # 只生成到临时目录并逐字节比较，不写工作区

约束：
- 类型文件由 schema 生成，不手写两份；生成器版本由 package-lock.json / uv.lock 锁定。
- 生成结果先写临时目录，--check 模式只比较；CI 不通过改写工作区来"修好"过期类型。
- 比较前统一换行为 LF，Windows 检出差异不影响结论。
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Target:
    name: str
    schema: str
    ts: str
    py: str


TARGETS = (
    Target(
        "blueprint-v2",
        "schemas/blueprint-v2.schema.json",
        "ui/generated/blueprint-v2.ts",
        "efw_studio/generated/blueprint_v2.py",
    ),
    Target(
        "blueprint-ir",
        "schemas/blueprint-ir.schema.json",
        "ui/generated/blueprint-ir.ts",
        "efw_studio/generated/blueprint_ir.py",
    ),
    Target(
        "component",
        "schemas/component.schema.json",
        "ui/generated/component.ts",
        "efw_studio/generated/component.py",
    ),
    Target(
        "schedule",
        "schemas/schedule.schema.json",
        "ui/generated/schedule.ts",
        "efw_studio/generated/schedule.py",
    ),
    Target(
        "layout",
        "schemas/layout.schema.json",
        "ui/generated/layout.ts",
        "efw_studio/generated/layout.py",
    ),
)


def npx() -> str:
    found = shutil.which("npx")
    if not found:
        raise SystemExit("找不到 npx：生成 TS 类型需要 Node 工具链")
    return found


def run(command: list[str], label: str) -> None:
    result = subprocess.run(command, cwd=REPO, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"[gen] {label} 失败（{result.returncode}）\n{result.stderr.strip()}")


def generate_ts(schema: Path, output: Path) -> None:
    run([npx(), "--no-install", "json2ts", "-i", str(schema), "-o", str(output)], f"json2ts {schema.name}")


def generate_py(schema: Path, output: Path) -> None:
    run(
        [
            sys.executable,
            "-W",
            "ignore::FutureWarning",
            "-m",
            "datamodel_code_generator",
            "--input",
            str(schema),
            "--input-file-type",
            "jsonschema",
            "--output-model-type",
            "typing.TypedDict",
            "--target-python-version",
            "3.10",
            "--disable-timestamp",
            "--output",
            str(output),
        ],
        f"datamodel-codegen {schema.name}",
    )


def read(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="由 schemas/*.schema.json 生成类型文件")
    parser.add_argument("--check", action="store_true", help="只比较，不写工作区")
    args = parser.parse_args()

    stale: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for target in TARGETS:
            schema = REPO / target.schema
            if not schema.is_file():
                raise SystemExit(f"[gen] 缺少 schema：{target.schema}")
            ts_out = work / f"{target.name}.ts"
            py_out = work / f"{target.name}.py"
            generate_ts(schema, ts_out)
            generate_py(schema, py_out)
            for produced, relative in ((ts_out, target.ts), (py_out, target.py)):
                expected = REPO / relative
                if args.check:
                    if not expected.is_file() or read(expected) != read(produced):
                        stale.append(relative)
                    continue
                expected.parent.mkdir(parents=True, exist_ok=True)
                expected.write_bytes(read(produced))
                print(f"[gen] {relative}")

    if stale:
        print("[gen] 以下类型文件与 schema 不一致，请运行 python tools/gen_types.py：")
        for relative in stale:
            print(f"  - {relative}")
        return 1
    if args.check:
        print(f"[gen] {len(TARGETS)} 份 schema 的类型文件均为最新")
    return 0


if __name__ == "__main__":
    sys.exit(main())
