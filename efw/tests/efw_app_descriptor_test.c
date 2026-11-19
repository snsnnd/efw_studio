#include "efw/efw.h"
#include "efw/platform/host.h"

#include <stdio.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            (void)fprintf(stderr, "check failed at line %d\n", __LINE__); \
            return 1; \
        } \
    } while (0)

static unsigned g_raw_runs;

static efw_status_t raw_poll(void *ctx)
{
    (void)ctx;
    ++g_raw_runs;
    return EFW_OK;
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
