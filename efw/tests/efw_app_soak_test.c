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

static unsigned g_task_runs;
static unsigned g_module_runs;

static efw_status_t task_poll(void *ctx)
{
    (void)ctx;
    ++g_task_runs;
    return EFW_OK;
}

static efw_status_t module_poll(void *ctx)
{
    (void)ctx;
    ++g_module_runs;
    return EFW_OK;
}

static const efw_task_descriptor_t g_task = {
    .name = "soak_task",
    .fn = task_poll,
    .ctx = 0,
    .config = {
        .period_ms = 1u,
        .deadline_ms = 1u,
        .budget_us = 1000u,
        .criticality = EFW_TASK_CRITICALITY_NORMAL,
        .overrun_policy = EFW_TASK_OVERRUN_RECORD,
        .callback_failure_policy = EFW_TASK_CALLBACK_FAILURE_FAIL_TICK,
    },
};

static const efw_module_ops_t g_module = {
    .name = "soak_module",
    .type = EFW_MODULE_APP,
    .ctx = 0,
    .poll = module_poll,
    .config = {
        .period_ms = 10u,
        .deadline_ms = 10u,
        .budget_us = 1000u,
        .criticality = EFW_MODULE_CRITICALITY_NORMAL,
        .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
        .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK,
    },
};

static int run_epoch(unsigned ticks, int add_module)
{
    efw_app_t app;
    efw_module_handle_t handle;
    unsigned before_task = g_task_runs;
    unsigned before_module = g_module_runs;
    unsigned index;

    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_add_task(&app, &g_task) == EFW_OK);
    if (add_module) CHECK(efw_app_add_module(&app, &g_module, &handle) == EFW_OK);
    CHECK(efw_app_start(&app) == EFW_OK);
    for (index = 0u; index < ticks; ++index) {
        efw_platform_host_advance_time(1u, 1000u);
        CHECK(efw_app_step(&app) == EFW_OK);
    }
    CHECK(g_task_runs - before_task == ticks);
    if (add_module) CHECK(g_module_runs - before_module >= ticks / 10u - 1u);
    CHECK(efw_app_stop(&app) == EFW_OK);
    return 0;
}

int main(void)
{
    int epoch;

    if (run_epoch(100000u, 1)) return 1;
    for (epoch = 0; epoch < 3; ++epoch) {
        if (run_epoch(1000u, 0)) return 1;
    }
    return 0;
}
