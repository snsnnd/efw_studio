"""Host backend generated build entry.

The compiler owns model semantics and graph artifacts.  The Host backend owns
the CMake entry and optional host main that turn generated C into a runnable
Host executable.  Keeping this here means the compiler no longer contains a
``backend == "host_cmake"`` branch.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath

from efw_studio.compiler.api import Artifact, BuildInputs, Diagnostic, DiagnosticLocation, EFW0340
from efw_studio.compiler.canonical import sha256_hex

MODEL_FILE = "efw.json"


def _safe_relative(value: str) -> bool:
    path = PurePosixPath(value)
    if not value or "\\" in value or path.is_absolute() or ".." in path.parts:
        return False
    # These characters change CMake argument/variable parsing; quoting is not enough.
    return re.search(r'[";:$\r\n\x00]', value) is None


def _cmake_quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _artifact(name: str, content: str) -> Artifact:
    return Artifact(name=name, content=content, sha256=sha256_hex(content.encode("utf-8")))


def host_main(tick_ms: int) -> str:
    return f"""#include <stdint.h>

#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"

#ifndef EFW_HOST_TICKS
#define EFW_HOST_TICKS 100u
#endif
#ifndef EFW_HOST_TICK_MS
#define EFW_HOST_TICK_MS {tick_ms}u
#endif

int main(void)
{{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 1;
    if (efw_generated_configure() != EFW_OK) return 2;
    if (efw_generated_start() != EFW_OK) return 3;
    for (uint32_t i = 0u; i < EFW_HOST_TICKS; ++i) {{
        efw_platform_host_advance_time(EFW_HOST_TICK_MS, EFW_HOST_TICK_MS * 1000u);
        if (efw_generated_step() != EFW_OK) return 4;
    }}
    if (efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) != EFW_OK) return 5;
    if (efw_generated_shutdown() != EFW_OK) return 6;
    return 0;
}}
"""


def build_artifacts(inputs: BuildInputs) -> tuple[tuple[Artifact, ...], tuple[Diagnostic, ...]]:
    """Generate CMakeLists and the optional generic host main for Host CMake."""
    diagnostics: list[Diagnostic] = []
    for value in (*inputs.user_sources, *inputs.include_roots):
        if not _safe_relative(value):
            diagnostics.append(
                Diagnostic(
                    code=EFW0340,
                    level="error",
                    phase="generate",
                    message=f"构建路径必须是项目内相对 POSIX 路径：{value!r}",
                    hint="移除绝对路径、反斜杠或 .. 段",
                    location=DiagnosticLocation(file=MODEL_FILE, json_pointer="/platform"),
                    subject="build:path",
                    reason="invalid-build-path",
                )
            )
    for name, value in inputs.defines:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            diagnostics.append(
                Diagnostic(
                    code=EFW0340,
                    level="error",
                    phase="generate",
                    message=f"构建宏名非法：{name!r}",
                    hint="宏名必须匹配 [A-Za-z_][A-Za-z0-9_]*",
                    location=DiagnosticLocation(file=MODEL_FILE, json_pointer="/build/defines"),
                    subject="build:define",
                    reason="invalid-build-define",
                )
            )
        elif re.search(r'[";$\r\n\x00]', value):
            diagnostics.append(
                Diagnostic(
                    code=EFW0340,
                    level="error",
                    phase="generate",
                    message=f"构建宏 {name!r} 的值包含非法字符",
                    hint='值不能包含引号、分号、$ 或换行',
                    location=DiagnosticLocation(file=MODEL_FILE, json_pointer="/build/defines"),
                    subject="build:define",
                    reason="invalid-build-define",
                )
            )
    if diagnostics:
        return (), tuple(diagnostics)

    target = re.sub(r"[^A-Za-z0-9_]", "_", inputs.project_name)
    if not target or target[0].isdigit():
        target = f"efw_{target or 'app'}"
    project_root = "${CMAKE_CURRENT_SOURCE_DIR}/.."
    lines = [
        "cmake_minimum_required(VERSION 3.16)",
        f"project({target} LANGUAGES C)",
        "",
        'set(EFW_ROOT "" CACHE PATH "EFW runtime root")',
        "if(NOT EFW_ROOT)",
        "  foreach(candidate",
        '      "${CMAKE_CURRENT_SOURCE_DIR}/../efw"',
        '      "${CMAKE_CURRENT_SOURCE_DIR}/../../efw"',
        '      "$ENV{EFW_ROOT}")',
        '    if(EXISTS "${candidate}/include/efw/efw.h")',
        '      set(EFW_ROOT "${candidate}")',
        "      break()",
        "    endif()",
        "  endforeach()",
        "endif()",
        'if(NOT EXISTS "${EFW_ROOT}/include/efw/efw.h")',
        '  message(FATAL_ERROR "找不到 EFW_ROOT；请通过 -DEFW_ROOT=<path> 指定 efw 目录")',
        "endif()",
        "",
        f'set(PROJECT_ROOT "{project_root}")',
        f"add_executable({target}",
        '  "${CMAKE_CURRENT_SOURCE_DIR}/efw_app.c"',
        '  "${CMAKE_CURRENT_SOURCE_DIR}/efw_slots.c"',
    ]
    if not inputs.has_user_main:
        lines.append('  "${CMAKE_CURRENT_SOURCE_DIR}/efw_host_main.c"')
    lines.extend(
        [
            '  "${EFW_ROOT}/src/efw_all.c"',
            '  "${EFW_ROOT}/src/platform/host.c"',
            *[f'  "${{PROJECT_ROOT}}/{source}"' for source in inputs.user_sources],
            ")",
            f"target_include_directories({target} PRIVATE",
            '  "${CMAKE_CURRENT_SOURCE_DIR}"',
            '  "${PROJECT_ROOT}"',
            '  "${EFW_ROOT}/include"',
            '  "${EFW_ROOT}/src"',
            *[f'  "${{PROJECT_ROOT}}/{root}"' for root in inputs.include_roots],
            ")",
            f"target_compile_features({target} PRIVATE c_std_11)",
            f"target_compile_definitions({target} PRIVATE EFW_HOST_TICK_MS={inputs.tick_ms}u)",
            "if(MSVC)",
            f"  target_compile_options({target} PRIVATE /utf-8 /experimental:c11atomics)",
            "else()",
            f"  target_link_libraries({target} PRIVATE m)",
            "endif()",
        ]
    )
    if inputs.defines:
        defines = " ".join(
            f'{name}="{_cmake_quote(value)}"' for name, value in inputs.defines
        )
        lines.append(f"target_compile_definitions({target} PRIVATE {defines})")
    lines.extend(
        [
            f"set_target_properties({target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY \"${{CMAKE_BINARY_DIR}}/bin\")",
            "",
        ]
    )
    artifacts: list[Artifact] = []
    if not inputs.has_user_main:
        artifacts.append(_artifact("generated/efw_host_main.c", host_main(inputs.tick_ms)))
    artifacts.append(_artifact("generated/CMakeLists.txt", "\n".join(lines)))
    return tuple(artifacts), ()


__all__ = ["build_artifacts", "host_main"]
