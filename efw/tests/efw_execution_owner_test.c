#include "efw/efw.h"
#include "efw/platform/host.h"
#include "internal/module_registry.h"

#include <stdio.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            (void)fprintf(stderr, "check failed at line %d\n", __LINE__); \
            return 1; \
        } \
    } while (0)

static unsigned g_scheduled_polls;
static unsigned g_manual_polls;

static efw_status_t scheduled_poll(void *ctx)
{
    (void)ctx;
    ++g_scheduled_polls;
    return EFW_OK;
}

static efw_status_t manual_poll(void *ctx)
{
    (void)ctx;
    ++g_manual_polls;
    return EFW_OK;
}

int main(void)
{
    static const efw_module_ops_t scheduled = {
        .name = "scheduled",
        .type = EFW_MODULE_APP,
        .ctx = 0,
        .poll = scheduled_poll,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 10u,
            .budget_us = 1000u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK,
        },
    };
    static const efw_module_ops_t manual = {
        .name = "manual",
        .type = EFW_MODULE_APP,
        .ctx = 0,
        .poll = manual_poll,
        .config = { 0 },
    };
    efw_app_t app;
    efw_module_handle_t scheduled_handle;
    efw_module_handle_t manual_handle;

    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_add_module(&app, &scheduled, &scheduled_handle) == EFW_OK);
    CHECK(efw_app_add_module(&app, &manual, &manual_handle) == EFW_OK);
    CHECK(efw_app_start(&app) == EFW_OK);

    /* The Scheduler bridge owns the scheduled module's poll. */
    CHECK(efw_module_poll("scheduled") == EFW_ERR_BUSY);
    CHECK(g_scheduled_polls == 0u);
    CHECK(g_manual_polls == 0u);

    efw_platform_host_set_time(10u, 10000u);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(g_scheduled_polls == 1u);
    CHECK(g_manual_polls == 0u);

    efw_platform_host_set_time(20u, 20000u);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(g_scheduled_polls == 2u);
    CHECK(g_manual_polls == 0u);

    /* The manual pump must skip the bridged module but run the unscheduled one. */
    CHECK(efw_module_poll_all() == EFW_OK);
    CHECK(g_scheduled_polls == 2u);
    CHECK(g_manual_polls == 1u);

    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(g_scheduled_polls == 2u);
    CHECK(g_manual_polls == 1u);
    return 0;
}
