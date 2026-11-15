"""Host 行为验证（§8.3）：从模型生成 C，编译链接真实 EFW 核心并跑确定性时钟。

没有 gcc（或可用的 ``wsl -e gcc``）时跳过，不把"未编译"伪装成通过。
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from efw_studio.cli import load_snapshot
from efw_studio.compiler.api import CompileOptions
from efw_studio.compiler.pipeline import compile_project

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "schemas" / "fixtures" / "sensor_demo_project"

HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "efw_slots.h"
#include "internal/scheduler.h"

int efw_demo_read_count(void);
int efw_demo_write_count(void);
float efw_demo_last_value(void);

static uint32_t g_now_ms;

static uint32_t clock_ms(void *user)
{
    (void)user;
    return g_now_ms;
}

static uint32_t clock_us(void *user)
{
    (void)user;
    return g_now_ms * 1000u;
}

static void report(const char *label)
{
    const efw_scheduler_slot_t *slot = NULL;
    uint32_t missed = 0u;
    if (efw_scheduler_get("task/sensing/sample_tick", &slot) == EFW_OK && slot) {
        missed = slot->missed_releases;
    }
    printf("%s read=%d write=%d last=%.1f missed=%u slot=%.1f\n",
           label, efw_demo_read_count(), efw_demo_write_count(),
           (double)efw_demo_last_value(), (unsigned)missed,
           (double)efw_slot_sensor_value_get());
}

int main(void)
{
    if (efw_init() != EFW_OK) return 1;
    if (efw_platform_host_init() != EFW_OK) return 2;
    if (efw_scheduler_set_time_providers(clock_ms, clock_us, NULL) != EFW_OK) return 3;
    if (efw_generated_prepare() != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;

    g_now_ms = 9u;
    efw_scheduler_tick(0u);
    report("t=9");
    g_now_ms = 10u;
    efw_scheduler_tick(0u);
    report("t=10");
    g_now_ms = 20u;
    efw_scheduler_tick(0u);
    report("t=20");
    g_now_ms = 45u;
    efw_scheduler_tick(0u);
    report("t=45");
    return 0;
}
'''

EXPECTED = [
    "t=9 read=0 write=0 last=0.0 missed=0 slot=0.0",
    "t=10 read=1 write=1 last=3.5 missed=0 slot=3.5",
    "t=20 read=2 write=2 last=3.5 missed=0 slot=3.5",
    "t=45 read=3 write=3 last=3.5 missed=1 slot=3.5",
]


def _detect_compiler() -> list[str] | None:
    """返回编译命令前缀：本机 gcc 或 WSL 内的 gcc。"""
    for prefix in (["gcc"], ["wsl", "-e", "gcc"]):
        if shutil.which(prefix[0]) is None:
            continue
        try:
            probe = subprocess.run(
                [*prefix, "--version"], capture_output=True, text=True, timeout=60, check=False
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0:
            return prefix
    return None


COMPILER = _detect_compiler()


class HostExecutionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if COMPILER is None:
            raise unittest.SkipTest("未找到 gcc 或 wsl -e gcc，跳过 Host 行为验证")
        cls.wsl = COMPILER[0] == "wsl"
        cls.work = tempfile.TemporaryDirectory(prefix="efw_runtime_")
        cls.addClassCleanup(cls.work.cleanup)
        cls.root = Path(cls.work.name)

        snapshot = load_snapshot(PROJECT)
        result = compile_project(snapshot, CompileOptions())
        if not result.ok:
            raise AssertionError("\n".join(item.message for item in result.diagnostics))
        for artifact in result.artifacts:
            target = cls.root / artifact.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(artifact.content, encoding="utf-8", newline="\n")
        (cls.root / "main.c").write_text(HARNESS, encoding="utf-8", newline="\n")

        sources = [
            REPO / "efw" / "src" / "efw_all.c",
            REPO / "efw" / "src" / "platform" / "host.c",
            cls.root / "generated" / "efw_app.c",
            cls.root / "generated" / "efw_slots.c",
            PROJECT / "src" / "sensing" / "sensor.c",
            cls.root / "main.c",
        ]
        command = [
            *COMPILER,
            "-std=c11",
            "-O1",
            f"-I{cls._path(REPO / 'efw' / 'include')}",
            f"-I{cls._path(REPO / 'efw' / 'src')}",
            f"-I{cls._path(cls.root / 'generated')}",
            *(cls._path(item) for item in sources),
            "-lm",
            "-o",
            cls._path(cls.root / "app"),
        ]
        build = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)
        if build.returncode != 0:
            raise AssertionError(f"Host 编译失败：\n{build.stdout}\n{build.stderr}")

    @classmethod
    def _path(cls, path: Path) -> str:
        if not cls.wsl:
            return str(path)
        normalized = Path(path).resolve().as_posix()
        drive, _, rest = normalized.partition(":/")
        return f"/mnt/{drive.lower()}/{rest}"

    def test_host_timing_and_value_propagation(self) -> None:
        target = self._path(self.root / "app")
        command = ["wsl", "-e", target] if self.wsl else [target]
        run = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(run.returncode, 0, msg=run.stderr)
        self.assertEqual(run.stdout.strip().splitlines(), EXPECTED)
