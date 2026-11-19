"""Host 行为验证：从模型生成 C，编译链接真实 EFW 核心并跑确定性时钟。

覆盖：
- sensor_demo：9/10/20/45 ms 的周期与值传播（§8.3）。
- branch_demo：logic.if 两个出口互斥，previous 读取上一 release 的值。

没有 gcc（或可用的 ``wsl -e gcc``）时跳过，不把"未编译"伪装成通过。
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from efw_studio.project_session import load_snapshot
from efw_studio.compiler.api import CompileOptions
from efw_studio.compiler.pipeline import compile_project

REPO = Path(__file__).resolve().parents[2]

SENSOR_HARNESS = r'''#include <stdio.h>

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
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    efw_platform_host_set_time(9u, 9u * 1000u);
    efw_generated_step();
    report("t=9");
    efw_platform_host_set_time(10u, 10u * 1000u);
    efw_generated_step();
    report("t=10");
    efw_platform_host_set_time(20u, 20u * 1000u);
    efw_generated_step();
    report("t=20");
    efw_platform_host_set_time(45u, 45u * 1000u);
    efw_generated_step();
    report("t=45");
    return 0;
}
'''

BRANCH_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "internal/scheduler.h"

int efw_demo_flag_calls(void);
int efw_demo_true_count(void);
int efw_demo_false_count(void);
bool efw_demo_last_true(void);
bool efw_demo_last_false(void);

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
    printf("%s flag=%d true=%d false=%d last_true=%d last_false=%d\n",
           label, efw_demo_flag_calls(), efw_demo_true_count(),
           efw_demo_false_count(), (int)efw_demo_last_true(),
           (int)efw_demo_last_false());
}

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    efw_platform_host_set_time(10u, 10u * 1000u);
    efw_generated_step();
    report("t=10");
    efw_platform_host_set_time(20u, 20u * 1000u);
    efw_generated_step();
    report("t=20");
    efw_platform_host_set_time(30u, 30u * 1000u);
    efw_generated_step();
    report("t=30");
    return 0;
}
'''


LATEST_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "internal/scheduler.h"

int efw_demo_record_count(void);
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
    printf("%s records=%d last=%.1f\n", label,
           efw_demo_record_count(), (double)efw_demo_last_value());
}

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    efw_platform_host_set_time(10u, 10u * 1000u);
    efw_generated_step();
    report("t=10");
    efw_platform_host_set_time(20u, 20u * 1000u);
    efw_generated_step();
    report("t=20");
    efw_platform_host_set_time(30u, 30u * 1000u);
    efw_generated_step();
    report("t=30");
    return 0;
}
'''

QUEUE_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "internal/scheduler.h"

int efw_demo_record_count(void);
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
    printf("%s records=%d last=%.1f\n", label,
           efw_demo_record_count(), (double)efw_demo_last_value());
}

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    efw_platform_host_set_time(10u, 10u * 1000u);
    efw_generated_step();
    report("t=10");
    efw_platform_host_set_time(20u, 20u * 1000u);
    efw_generated_step();
    report("t=20");
    efw_platform_host_set_time(30u, 30u * 1000u);
    efw_generated_step();
    report("t=30");
    efw_platform_host_set_time(40u, 40u * 1000u);
    efw_generated_step();
    report("t=40");
    efw_platform_host_set_time(50u, 50u * 1000u);
    efw_generated_step();
    report("t=50");
    return 0;
}
'''


STATE_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "internal/scheduler.h"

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
    printf("%s state=%u\n", label,
           (unsigned)efw_generated_state_current(EFW_GENERATED_FSM_MAIN_MACHINE));
}

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    efw_platform_host_set_time(50u, 50u * 1000u);
    efw_generated_step();
    report("t=50");

    if (efw_generated_state_post(EFW_GENERATED_FSM_MAIN_MACHINE,
                                 EFW_GENERATED_FSM_MAIN_EVENT_START) != EFW_OK) return 8;
    efw_platform_host_set_time(100u, 100u * 1000u);
    efw_generated_step();
    report("t=100");

    if (efw_generated_state_post(EFW_GENERATED_FSM_MAIN_MACHINE,
                                 EFW_GENERATED_FSM_MAIN_EVENT_STOP) != EFW_OK) return 9;
    if (efw_generated_state_post(EFW_GENERATED_FSM_MAIN_MACHINE,
                                 EFW_GENERATED_FSM_MAIN_EVENT_RESET) != EFW_OK) return 10;
    efw_platform_host_set_time(150u, 150u * 1000u);
    efw_generated_step();
    report("t=150");

    efw_platform_host_set_time(200u, 200u * 1000u);
    efw_generated_step();
    report("t=200");

    efw_platform_host_set_time(250u, 250u * 1000u);
    efw_generated_step();
    report("t=250");
    return 0;
}
'''


LIFECYCLE_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "internal/scheduler.h"

int efw_demo_log_count(void);
int efw_demo_log_at(int index);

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

static void report_log(const char *label)
{
    int count = efw_demo_log_count();
    int index;
    printf("%s=", label);
    for (index = 0; index < count; ++index) {
        printf("%s%d", index == 0 ? "" : ",", efw_demo_log_at(index));
    }
    printf("\n");
}

int main(void)
{
    efw_status_t status;

    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;

    status = efw_generated_configure();
    printf("configure=%d\n", (int)status);
    report_log("configure_log");

    if (status == EFW_OK) {
        if (efw_generated_start() != EFW_OK) return 5;
        efw_platform_host_set_time(10u, 10u * 1000u);
        efw_generated_step();
        if (efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) != EFW_OK) return 7;
    }

    status = efw_generated_shutdown();
    printf("shutdown=%d\n", (int)status);
    report_log("shutdown_log");
    return 0;
}
'''


RECORD_FLOW_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "efw_slots.h"
#include "internal/scheduler.h"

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
    Sample value;
    efw_slot_sub_payload_get(&value);
    printf("%s value=%d\n", label, value.value);
}

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    report("t=0");
    efw_platform_host_set_time(10u, 10u * 1000u);
    efw_generated_step();
    report("t=10");
    efw_platform_host_set_time(20u, 20u * 1000u);
    efw_generated_step();
    report("t=20");
    return 0;
}
'''

RECORD_HOOKS_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "efw_slots.h"
#include "internal/scheduler.h"

void Ctx_SetBase(int value);
int Ctx_Base(void);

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
    Sample value;
    efw_slot_sub_payload_get(&value);
    printf("%s base=%d value=%d\n", label, Ctx_Base(), value.value);
}

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    Ctx_SetBase(10);
    report("t=0");
    efw_platform_host_set_time(10u, 10u * 1000u);
    efw_generated_step();
    report("t=10");
    efw_platform_host_set_time(20u, 20u * 1000u);
    efw_generated_step();
    report("t=20");
    return 0;
}
'''


CONTEXT_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "efw_slots.h"
#include "internal/scheduler.h"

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
    printf("%s a=%d b=%d\n", label,
           (int)efw_slot_a_value_get(), (int)efw_slot_b_value_get());
}

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    efw_platform_host_set_time(10u, 10u * 1000u);
    efw_generated_step();
    report("t=10");
    efw_platform_host_set_time(20u, 20u * 1000u);
    efw_generated_step();
    report("t=20");
    return 0;
}
'''


GENERATED_LIFECYCLE_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "internal/scheduler.h"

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

int main(void)
{

    printf("start_before_configure=%d\n", efw_generated_start() == EFW_ERR_INVALID_STATE);
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    printf("start_after_prepare=%d\n", efw_generated_start() == EFW_ERR_INVALID_STATE);
    if (efw_generated_configure() != EFW_OK) return 5;
    printf("start=%d\n", efw_generated_start() == EFW_OK);
    printf("start_again=%d\n", efw_generated_start() == EFW_OK);

    efw_platform_host_set_time(10u, 10u * 1000u);
    if (efw_generated_step() != EFW_OK) return 6;
    if (efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) != EFW_OK) return 7;
    printf("shutdown=%d\n", efw_generated_shutdown() == EFW_OK);
    printf("shutdown_again=%d\n", efw_generated_shutdown() == EFW_OK);
    printf("safe_stop=%d\n", efw_lifecycle_get_state() == EFW_LIFECYCLE_SAFE_STOP);
    printf("start_safe_stop=%d\n", efw_generated_start() == EFW_ERR_INVALID_STATE);
    return 0;
}
'''


GENERATED_SHUTDOWN_RETRY_HARNESS = r'''#include <stdio.h>

#include "efw/efw.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"
#include "internal/scheduler.h"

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

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 4;
    if (efw_generated_configure() != EFW_OK) return 5;
    if (efw_generated_start() != EFW_OK) return 6;

    printf("shutdown_running=%d\n", efw_generated_shutdown() == EFW_ERR_INVALID_STATE);
    if (efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) != EFW_OK) return 7;
    printf("shutdown_after_maintenance=%d\n", efw_generated_shutdown() == EFW_OK);
    return 0;
}
'''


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


class _HostBuild:
    """把 fixture 生成的 C 与 harness 编译成可执行文件。"""

    def __init__(self, project: Path, harness: str):
        self.project = project
        self.wsl = COMPILER is not None and COMPILER[0] == "wsl"
        self.work = tempfile.TemporaryDirectory(prefix="efw_runtime_")
        self.root = Path(self.work.name)

        snapshot = load_snapshot(project)
        result = compile_project(snapshot, CompileOptions())
        if not result.ok:
            self.work.cleanup()
            raise AssertionError("\n".join(item.message for item in result.diagnostics))
        for artifact in result.artifacts:
            target = self.root / artifact.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(artifact.content, encoding="utf-8", newline="\n")
        (self.root / "main.c").write_text(harness, encoding="utf-8", newline="\n")

        sources = [
            REPO / "efw" / "src" / "efw_all.c",
            REPO / "efw" / "src" / "platform" / "host.c",
            self.root / "generated" / "efw_app.c",
            self.root / "generated" / "efw_slots.c",
        ]
        sources.extend(self._user_sources())
        sources.append(self.root / "main.c")
        command = [
            *COMPILER,
            "-std=c11",
            "-O1",
            f"-I{self.path(REPO / 'efw' / 'include')}",
            f"-I{self.path(REPO / 'efw' / 'src')}",
            f"-I{self.path(self.root / 'generated')}",
            f"-I{self.path(self.project)}",
            *(self.path(item) for item in sources),
            "-lm",
            "-o",
            self.path(self.root / "app"),
        ]
        build = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)
        if build.returncode != 0:
            self.work.cleanup()
            raise AssertionError(f"Host 编译失败：\n{build.stdout}\n{build.stderr}")

    def _user_sources(self) -> list[Path]:
        root = self.project
        return sorted(
            path for path in root.rglob("*") if path.is_file() and path.suffix == ".c"
        )

    def path(self, path: Path) -> str:
        if not self.wsl:
            return str(path)
        normalized = Path(path).resolve().as_posix()
        drive, _, rest = normalized.partition(":/")
        return f"/mnt/{drive.lower()}/{rest}"

    def run(self) -> str:
        target = self.path(self.root / "app")
        command = ["wsl", "-e", target] if self.wsl else [target]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
        if result.returncode != 0:
            raise AssertionError(f"Host 运行失败（exit {result.returncode}）：\n{result.stdout}\n{result.stderr}")
        return result.stdout

    def cleanup(self) -> None:
        self.work.cleanup()


class HostCase(unittest.TestCase):
    project = Path()
    harness = ""
    expected: list[str] = []

    @classmethod
    def setUpClass(cls) -> None:
        if cls is HostCase:
            raise unittest.SkipTest("HostCase 是共享基类")
        if COMPILER is None:
            raise unittest.SkipTest("未找到 gcc 或 wsl -e gcc，跳过 Host 行为验证")
        cls.build = _HostBuild(cls.project, cls.harness)
        cls.addClassCleanup(cls.build.cleanup)

    def test_behavior(self) -> None:
        self.assertEqual(self.build.run().strip().splitlines(), self.expected)


class SensorDemoTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "sensor_demo_project"
    harness = SENSOR_HARNESS
    expected = [
        "t=9 read=0 write=0 last=0.0 missed=0 slot=0.0",
        "t=10 read=1 write=1 last=3.5 missed=0 slot=3.5",
        "t=20 read=2 write=2 last=3.5 missed=0 slot=3.5",
        "t=45 read=3 write=3 last=3.5 missed=1 slot=3.5",
    ]


class GeneratedLifecycleTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "sensor_demo_project"
    harness = GENERATED_LIFECYCLE_HARNESS
    expected = [
        "start_before_configure=1",
        "start_after_prepare=1",
        "start=1",
        "start_again=1",
        "shutdown=1",
        "shutdown_again=1",
        "safe_stop=1",
        "start_safe_stop=1",
    ]


class GeneratedShutdownRetryTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "sensor_demo_project"
    harness = GENERATED_SHUTDOWN_RETRY_HARNESS
    expected = [
        "shutdown_running=1",
        "shutdown_after_maintenance=1",
    ]


class BranchDemoTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "branch_demo_project"
    harness = BRANCH_HARNESS
    expected = [
        "t=10 flag=1 true=1 false=0 last_true=0 last_false=0",
        "t=20 flag=2 true=1 false=1 last_true=0 last_false=1",
        "t=30 flag=3 true=2 false=1 last_true=0 last_false=1",
    ]


class LatestTopicTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "topic_latest_project"
    harness = LATEST_HARNESS
    expected = [
        "t=10 records=1 last=1.0",
        "t=20 records=2 last=2.0",
        "t=30 records=3 last=3.0",
    ]


class QueueTopicTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "topic_queue_project"
    harness = QUEUE_HARNESS
    expected = [
        "t=10 records=0 last=0.0",
        "t=20 records=0 last=0.0",
        "t=30 records=0 last=0.0",
        "t=40 records=0 last=0.0",
        "t=50 records=1 last=1.0",
    ]


class StateMachineTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "state_demo_project"
    harness = STATE_HARNESS
    expected = [
        "t=50 state=0",
        "t=100 state=1",
        "t=150 state=2",
        "t=200 state=1",
        "t=250 state=0",
    ]


class LifecycleOrderTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "lifecycle_demo_project"
    harness = LIFECYCLE_HARNESS
    expected = [
        "configure=0",
        "configure_log=1,2,3,4",
        "shutdown=0",
        "shutdown_log=1,2,3,4,8,9",
    ]


class LifecycleRollbackTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "lifecycle_fail_project"
    harness = LIFECYCLE_HARNESS
    expected = [
        "configure=-1",
        "configure_log=1,2,3,9",
        "shutdown=0",
        "shutdown_log=1,2,3,9",
    ]


class RecordFlowTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "record_flow_project"
    harness = RECORD_FLOW_HARNESS
    expected = [
        "t=0 value=0",
        "t=10 value=42",
        "t=20 value=42",
    ]


class RecordHooksTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "record_hooks_project"
    harness = RECORD_HOOKS_HARNESS
    expected = [
        "t=0 base=10 value=0",
        "t=10 base=11 value=11",
        "t=20 base=12 value=12",
    ]


class ContextDemoTest(HostCase):
    project = REPO / "schemas" / "fixtures" / "context_demo_project"
    harness = CONTEXT_HARNESS
    expected = [
        "t=10 a=1 b=1",
        "t=20 a=2 b=2",
    ]
