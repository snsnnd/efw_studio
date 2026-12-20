#include "efw/efw.h"
#include "internal/scheduler.h"
#include "efw/platform/host.h"

#include <stdatomic.h>
#include <stdio.h>
#include <threads.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            (void)fprintf(stderr, "check failed at line %d\n", __LINE__); \
            return 1; \
        } \
    } while (0)

static unsigned g_raw_runs;
static atomic_bool g_blocking_entered;
static atomic_bool g_blocking_release;

static efw_status_t raw_poll(void *ctx)
{
    (void)ctx;
    ++g_raw_runs;
    return EFW_OK;
}

static efw_status_t blocking_poll(void *ctx)
{
    (void)ctx;
    atomic_store_explicit(&g_blocking_entered, true, memory_order_release);
    while (!atomic_load_explicit(&g_blocking_release, memory_order_acquire)) {
        thrd_yield();
    }
    return EFW_OK;
}

static int scheduler_worker(void *ctx)
{
    (void)ctx;
    return efw_scheduler_tick(0u) == EFW_OK ? 0 : 1;
}

int main(void)
{
    efw_app_t app;
    static const efw_task_descriptor_t raw = {
        .name = "raw_task",
        .fn = raw_poll,
        .ctx = 0,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 10u,
            .budget_us = 1000u,
            .criticality = EFW_TASK_CRITICALITY_NORMAL,
            .overrun_policy = EFW_TASK_OVERRUN_RECORD,
            .callback_failure_policy = EFW_TASK_CALLBACK_FAILURE_FAIL_TICK,
        },
    };
    static const efw_task_descriptor_t blocking = {
        .name = "blocking_task",
        .fn = blocking_poll,
        .ctx = 0,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_TASK_CRITICALITY_NORMAL,
            .overrun_policy = EFW_TASK_OVERRUN_RECORD,
            .callback_failure_policy = EFW_TASK_CALLBACK_FAILURE_FAIL_TICK,
        },
    };

    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_add_task(&app, &raw) == EFW_OK);
    CHECK(app.task_count == 1u);
    CHECK(efw_app_add_task(&app, &raw) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_app_add_task(&app, 0) == EFW_ERR_INVALID);

    CHECK(efw_app_start(&app) == EFW_OK);
    CHECK(efw_app_add_task(&app, &raw) != EFW_OK);
    CHECK(efw_app_remove_task(&app, "raw_task") == EFW_ERR_INVALID_STATE);

    efw_platform_host_set_time(10u, 10000u);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(g_raw_runs == 1u);
    efw_platform_host_set_time(20u, 20000u);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(g_raw_runs == 2u);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_app_remove_task(&app, "raw_task") == EFW_OK);
    CHECK(app.task_count == 0u);
    CHECK(efw_app_remove_task(&app, "raw_task") == EFW_ERR_NOT_FOUND);
    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_SAFE_STOP);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(app.task_count == 0u);

    /* A scheduler-owned task can make unregister transiently fail.  Stop must
     * retain the descriptor and retry cleanup after the scheduler quiesces. */
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_add_task(&app, &blocking) == EFW_OK);
    CHECK(efw_app_start(&app) == EFW_OK);
    atomic_init(&g_blocking_entered, false);
    atomic_init(&g_blocking_release, false);
    efw_platform_host_set_time(10u, 10000u);
    {
        thrd_t worker;
        int worker_result = -1;
        CHECK(thrd_create(&worker, scheduler_worker, 0) == thrd_success);
        for (uint32_t i = 0u; i < 1000000u; ++i) {
            if (atomic_load_explicit(&g_blocking_entered, memory_order_acquire)) break;
            thrd_yield();
        }
        CHECK(atomic_load_explicit(&g_blocking_entered, memory_order_acquire));
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
        CHECK(efw_app_stop(&app) == EFW_ERR_NOT_READY);
        CHECK(app.task_count == 1u);
        atomic_store_explicit(&g_blocking_release, true, memory_order_release);
        CHECK(thrd_join(worker, &worker_result) == thrd_success);
        CHECK(worker_result == 0);
    }
    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(app.task_count == 0u);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_SAFE_STOP);

    /* A new epoch can prepare a clean app and dispatch a new descriptor. */
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(app.task_count == 0u);
    CHECK(efw_app_add_task(&app, &raw) == EFW_OK);
    CHECK(efw_app_start(&app) == EFW_OK);
    efw_platform_host_set_time(30u, 30000u);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(g_raw_runs == 3u);
    CHECK(efw_app_stop(&app) == EFW_OK);
    return 0;
}
