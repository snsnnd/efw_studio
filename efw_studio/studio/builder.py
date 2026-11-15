"""构建：宿主 CMake + GCC 验证，或 arm-none-eabi 裸机目标构建。"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import errors as E
from .errors import StudioError, issue, pointer
from .model import TARGET_TOOLCHAIN, Project

DIAG_RE = re.compile(
    r"^(?P<file>[^:\n]+):(?P<line>\d+):(?:(?P<col>\d+):)?\s*"
    r"(?P<sev>fatal error|error|warning):\s*(?P<msg>.*?)"
    r"(?:\s*\[(?P<code>-W[^\]]+)\])?$"
)
LINK_HINTS = ("undefined reference", "ld returned", "collect2:", "linker command failed", "overflowed by")


@dataclass
class BuildResult:
    ok: bool
    diagnostics: list[dict] = field(default_factory=list)
    log_path: str = ""
    returncode: int = 0
    artifacts: dict[str, str] = field(default_factory=dict)
    size: dict | None = None


def find_tool(name: str) -> str | None:
    return shutil.which(name)


def find_compiler() -> str | None:
    for name in ("gcc", "cc", "clang"):
        found = find_tool(name)
        if found:
            return found
    return None


def find_target_compiler() -> str | None:
    return find_tool("arm-none-eabi-gcc")


def require_tools(toolchain: str = "gcc") -> tuple[str, str]:
    cmake = find_tool("cmake")
    if not cmake:
        raise StudioError(
            E.TOOLING,
            "找不到 cmake",
            hint="安装 CMake 3.16+ 并加入 PATH",
            exit_code=E.EXIT_ENV,
        )
    if toolchain == TARGET_TOOLCHAIN:
        compiler = find_target_compiler()
        if not compiler:
            raise StudioError(
                E.TOOLING,
                "找不到 arm-none-eabi-gcc",
                hint="安装 ARM GNU Toolchain 并加入 PATH",
                exit_code=E.EXIT_ENV,
            )
        if not find_tool("arm-none-eabi-size"):
            raise StudioError(
                E.TOOLING,
                "找不到 arm-none-eabi-size",
                hint="ARM GNU Toolchain 应与 arm-none-eabi-size 一同安装",
                exit_code=E.EXIT_ENV,
            )
        return cmake, compiler
    compiler = find_compiler()
    if not compiler:
        raise StudioError(
            E.TOOLING,
            "找不到 C 编译器（gcc/cc/clang）",
            hint="安装 GCC 或 Clang 并加入 PATH",
            exit_code=E.EXIT_ENV,
        )
    return cmake, compiler


def build(project: Project, verbose: bool = False) -> BuildResult:
    cross = project.toolchain == TARGET_TOOLCHAIN
    cmake, compiler = require_tools(project.toolchain)
    generated = project.generated_dir()
    if not (generated / "CMakeLists.txt").is_file():
        raise StudioError(
            E.GENERATED_MODIFIED,
            "generated/CMakeLists.txt 不存在",
            path=pointer("sources", "generated_dir"),
            hint="先运行 efw gen",
        )
    build_dir = project.root / ("build-target" if cross else "build")
    build_dir.mkdir(parents=True, exist_ok=True)

    configure = [
        cmake,
        "-S",
        str(generated),
        "-B",
        str(build_dir),
        "-DCMAKE_BUILD_TYPE=Debug",
        f"-DCMAKE_C_COMPILER={compiler}",
    ]
    compile_cmd = [cmake, "--build", str(build_dir)]
    log_path = build_dir / "build.log"

    transcript: list[str] = []
    for command in (configure, compile_cmd):
        completed = subprocess.run(
            command,
            cwd=str(project.root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        transcript.append("$ " + " ".join(command) + "\n" + completed.stdout)
        if completed.returncode != 0:
            break

    log_path.write_text("\n".join(transcript), encoding="utf-8", newline="\n")
    text = "\n".join(transcript)
    diagnostics = parse_diagnostics(text)
    ok = (completed.returncode == 0) and not any(d["severity"] == "error" for d in diagnostics)
    if not ok and not any(d["severity"] == "error" for d in diagnostics):
        diagnostics.append(
            issue(E.BUILD_FAILED, None, "构建失败，未解析到具体诊断，见日志", str(log_path.name))
        )
        diagnostics[-1]["severity"] = "error"
        diagnostics[-1]["code"] = E.BUILD_FAILED

    result = BuildResult(
        ok=ok,
        diagnostics=diagnostics,
        log_path=str(log_path.relative_to(project.root).as_posix()),
        returncode=completed.returncode,
    )
    if ok and cross:
        _collect_target_artifacts(project, build_dir, result)
    return result


def _collect_target_artifacts(project: Project, build_dir: Path, result: BuildResult) -> None:
    for suffix in ("elf", "bin", "hex", "map"):
        path = build_dir / f"efw_app.{suffix}"
        if path.is_file():
            result.artifacts[suffix] = path.relative_to(project.root).as_posix()
    result.size = measure_size(project, build_dir / "efw_app.elf")


def measure_size(project: Project, elf: Path) -> dict:
    tool = find_tool("arm-none-eabi-size") or "arm-none-eabi-size"
    completed = subprocess.run(
        [tool, str(elf)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise StudioError(E.TOOLING, "arm-none-eabi-size 执行失败", hint=completed.stdout.strip())
    fields = completed.stdout.strip().splitlines()[-1].split()
    text_bytes, data_bytes, bss_bytes = (int(value) for value in fields[:3])
    target = project.data.get("target") or {}
    flash_limit = int(target.get("flash_kb", 0)) * 1024
    ram_limit = int(target.get("ram_kb", 0)) * 1024
    flash_bytes = text_bytes + data_bytes
    ram_bytes = data_bytes + bss_bytes
    return {
        "text": text_bytes,
        "data": data_bytes,
        "bss": bss_bytes,
        "flash_bytes": flash_bytes,
        "ram_bytes": ram_bytes,
        "flash_limit": flash_limit,
        "ram_limit": ram_limit,
    }


def parse_diagnostics(text: str) -> list[dict]:
    diagnostics: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        match = DIAG_RE.match(line)
        if match:
            item = {
                "file": match.group("file"),
                "line": int(match.group("line")),
                "severity": "error" if match.group("sev") in ("error", "fatal error") else "warning",
                "message": match.group("msg").strip(),
            }
            if match.group("col"):
                item["column"] = int(match.group("col"))
            item["code"] = match.group("code") or ("GCC" if item["severity"] == "error" else "-Wunknown")
            diagnostics.append(item)
            continue
        if any(hint in line for hint in LINK_HINTS):
            diagnostics.append({"severity": "error", "code": "LINK", "message": line})
    return diagnostics
