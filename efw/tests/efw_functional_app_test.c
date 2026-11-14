#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/scheduler.h"
#include "efw/platform/host.h"

#include <stdio.h>
#include <string.h>

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); \
    return 1; } } while (0)

static efw_app_t app;
static efw_app_t other;
static unsigned ids[] = { 0u, 1u };
static unsigned initialized[2], started[2], stopped[2];
static unsigned log_ids[16];
static size_t log_count;
static efw_status_t init_result, start_result, stop_result, poll_result;
static efw_status_t nested_result;

static efw_status_t initialize(void *ctx)
{
    unsigned id = *(unsigned *)ctx;
    ++initialized[id];
    return id == 0u ? init_result : EFW_OK;
}

static efw_status_t start_module(void *ctx)
{
    unsigned id = *(unsigned *)ctx;
    ++started[id];
    nested_result = efw_app_step(&app);
    return id == 0u ? start_result : EFW_OK;
}

static efw_status_t stop_module(void *ctx)
{
    unsigned id = *(unsigned *)ctx;
    ++stopped[id];
    return id == 0u ? stop_result : EFW_OK;
}

static efw_status_t poll_module(void *ctx)
{
    if (log_count >= sizeof(log_ids) / sizeof(log_ids[0])) return EFW_ERR_FULL;
    log_ids[log_count++] = *(unsigned *)ctx;
    nested_result = efw_app_stop(&app);
    return poll_result;
}

static const efw_module_ops_t provider = {
    .name = "provider", .type = EFW_MODULE_SERVICE, .priority = 20u,
    .ctx = &ids[0], .init = initialize, .start = start_module,
    .stop = stop_module, .poll = poll_module,
    .config = { .period_ms = 10u }
};
static const efw_module_ops_t consumer = {
    .name = "consumer", .type = EFW_MODULE_APP,
    .ctx = &ids[1], .init = initialize, .start = start_module,
    .stop = stop_module, .poll = poll_module,
    .config = { .period_ms = 20u }
};
static efw_module_handle_t provider_handle;
static efw_module_handle_t consumer_handle;

static int reset(void)
{
    CHECK(efw_init() == EFW_OK); /* Explicit reset invalidates any prior test app. */
    memset(&app, 0, sizeof(app));
    memset(&other, 0, sizeof(other));
    memset(initialized, 0, sizeof(initialized));
    memset(started, 0, sizeof(started));
    memset(stopped, 0, sizeof(stopped));
    log_count = 0u;
    init_result = start_result = stop_result = poll_result = EFW_OK;
    return 0;
}

static int setup(void)
{
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_add_module(&app, &consumer, &consumer_handle) == EFW_OK);
    CHECK(efw_app_add_module(&app, &provider, &provider_handle) == EFW_OK);
    CHECK(efw_app_add_dependency(&app, consumer_handle, provider_handle) == EFW_OK);
    return 0;
}

static int test_lifecycle(void)
{
    const efw_module_ops_t *ops;
    CHECK(reset() == 0);
    CHECK(setup() == 0);
    CHECK(initialized[0] == 0u && started[0] == 0u && log_count == 0u);
    CHECK(efw_module_get(provider.name, &ops) == EFW_OK && ops == &provider);
    CHECK(efw_scheduler_tick(10u) == EFW_OK); /* Configured tasks remain paused. */
    CHECK(log_count == 0u);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_start(&app) == EFW_OK);
    CHECK(nested_result == EFW_ERR_BUSY);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_RUNNING);
    CHECK(efw_app_start(&app) == EFW_OK);
    CHECK(initialized[0] == 1u && started[0] == 1u);
    CHECK(efw_app_add_module(&app, &provider, &provider_handle) == EFW_ERR_FROZEN);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(nested_result == EFW_ERR_BUSY);
    CHECK(log_count == 2u && log_ids[0] == 0u && log_ids[1] == 1u);
    log_count = 0u;
    efw_platform_host_advance_time(10u, 10000u);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(log_count == 1u && log_ids[0] == 0u);
    log_count = 0u;
    efw_platform_host_advance_time(10u, 10000u);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(log_count == 2u && log_ids[0] == 0u && log_ids[1] == 1u);
    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_SAFE_STOP);
    CHECK(stopped[0] == 1u && stopped[1] == 1u);
    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(stopped[0] == 1u);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_start(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_module_count() == 0u && efw_scheduler_task_count() == 0u);
    CHECK(efw_app_stop(&app) == EFW_OK);
    return 0;
}

static int test_configuration(void)
{
    static const efw_module_ops_t legacy = {
        .name = "legacy", .type = EFW_MODULE_APP,
        .config = { .period_ms = 5u, .budget_us = 100u,
                    .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_RECORD }
    };
    efw_module_ops_t duplicate = provider;
    efw_module_ops_t consumer_lifecycle = consumer;
    efw_module_ops_t huge = provider;
    efw_module_handle_t handle;
    const efw_scheduler_slot_t *slot;
    consumer_lifecycle.config.period_ms = 0u;
    huge.config.period_ms = UINT32_MAX;
    CHECK(reset() == 0);
    CHECK(efw_app_prepare(0, efw_platform_host_init) == EFW_ERR_INVALID);
    CHECK(efw_app_prepare(&app, 0) == EFW_ERR_INVALID);
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_add_module(&app, 0, &handle) == EFW_ERR_INVALID);
    CHECK(efw_app_add_module(&app, &provider, 0) == EFW_ERR_INVALID);
    CHECK(efw_app_add_dependency(&app, consumer_handle, provider_handle) == EFW_ERR_NOT_FOUND);
    CHECK(efw_app_add_module(&app, &huge, &handle) == EFW_ERR_RANGE);
    CHECK(efw_module_count() == 0u && efw_scheduler_task_count() == 0u);
    CHECK(efw_app_add_module(&app, &provider, &provider_handle) == EFW_OK);
    CHECK(efw_app_add_module(&app, &provider, &handle) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_app_add_module(&app, &duplicate, &handle) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_module_count() == 1u && efw_scheduler_task_count() == 1u);
    CHECK(efw_app_add_module(&app, &consumer_lifecycle, &consumer_handle) == EFW_OK);
    CHECK(efw_app_add_dependency(&app, consumer_handle, provider_handle) == EFW_OK);
    CHECK(efw_app_add_dependency(&app, consumer_handle, provider_handle) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_app_add_dependency(&app, provider_handle, consumer_handle) == EFW_ERR_INVALID);
    CHECK(efw_app_add_module(&app, &legacy, &handle) == EFW_OK);
    CHECK(efw_scheduler_get(legacy.name, &slot) == EFW_OK);
    CHECK(slot->def.config.period_ms == 5u && slot->def.config.budget_us == 100u);
    CHECK(efw_app_start(&app) == EFW_OK);
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(log_count == 1u && log_ids[0] == 0u); /* zero period is lifecycle-only. */
    CHECK(efw_app_stop(&app) == EFW_OK);

    /* Scheduler exhaustion must roll back the newly added Module. */
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    {
        static efw_module_ops_t modules[EFW_MAX_SCHEDULER_TASKS + 1u];
        static char names[EFW_MAX_SCHEDULER_TASKS + 1u][24];
        CHECK(EFW_MAX_MODULES > EFW_MAX_SCHEDULER_TASKS);
        for (size_t i = 0; i <= EFW_MAX_SCHEDULER_TASKS; ++i) {
            (void)snprintf(names[i], sizeof(names[i]), "capacity_%u", (unsigned)i);
            modules[i] = (efw_module_ops_t){ .name = names[i], .type = EFW_MODULE_APP };
            modules[i].config.period_ms = 10u;
            CHECK(efw_app_add_module(&app, &modules[i], &handle) ==
                  (i == EFW_MAX_SCHEDULER_TASKS ? EFW_ERR_FULL : EFW_OK));
        }
        CHECK(efw_module_count() == EFW_MAX_SCHEDULER_TASKS);
        modules[EFW_MAX_SCHEDULER_TASKS].config.period_ms = 0u;
        CHECK(efw_app_add_module(&app, &modules[EFW_MAX_SCHEDULER_TASKS], &handle) == EFW_OK);
    }
    CHECK(efw_app_stop(&app) == EFW_OK);
    return 0;
}

static efw_status_t no_platform(void) { return EFW_OK; }
static efw_status_t bad_platform(void) { return EFW_ERR_IO; }

static efw_status_t safe_output_result;
static unsigned safe_output_calls;
static uint32_t safe_clock(void *user) { (void)user; return 0u; }
static efw_platform_critical_state_t safe_enter(void *user) { (void)user; return 0u; }
static void safe_exit(void *user, efw_platform_critical_state_t state)
{ (void)user; (void)state; }
static void safe_barrier(void *user) { (void)user; }
static bool safe_isr(void *user) { (void)user; return false; }
static efw_status_t safe_action(efw_platform_fault_action_t action, void *user)
{
    (void)user;
    if (action != EFW_PLATFORM_FAULT_SAFE_STATE) return EFW_ERR_UNSUPPORTED;
    ++safe_output_calls;
    return safe_output_result;
}
static efw_status_t safe_platform(void)
{
    static const efw_platform_ops_t ops = {
        .time_ms = safe_clock, .time_us = safe_clock,
        .critical_enter = safe_enter, .critical_exit = safe_exit,
        .memory_barrier = safe_barrier, .in_isr = safe_isr, .fault_action = safe_action
    };
    return efw_platform_init(&ops);
}

static int test_failures(void)
{
    CHECK(reset() == 0);
    CHECK(efw_app_prepare(&app, bad_platform) == EFW_ERR_IO);
    CHECK(efw_app_prepare(&app, no_platform) == EFW_ERR_NOT_READY);
    CHECK(setup() == 0);
    init_result = EFW_ERR_IO;
    CHECK(efw_app_start(&app) == EFW_ERR_IO);
    CHECK(initialized[1] == 0u && started[1] == 0u);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_stop(&app) == EFW_OK);

    CHECK(reset() == 0);
    CHECK(setup() == 0);
    start_result = EFW_ERR_IO;
    CHECK(efw_app_start(&app) == EFW_ERR_IO);
    CHECK(started[0] == 1u && started[1] == 0u);
    CHECK(stopped[0] == 1u && stopped[1] == 1u);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_stop(&app) == EFW_OK);

    CHECK(reset() == 0);
    CHECK(setup() == 0);
    CHECK(efw_app_start(&app) == EFW_OK);
    poll_result = EFW_ERR_IO;
    CHECK(efw_app_step(&app) == EFW_ERR_IO);
    poll_result = EFW_OK;
    stop_result = EFW_ERR_IO;
    CHECK(efw_app_stop(&app) == EFW_ERR_IO);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_MAINTENANCE);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_prepare(&other, efw_platform_host_init) == EFW_ERR_BUSY);
    stop_result = EFW_OK;
    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(stopped[0] == 2u && stopped[1] == 1u);

    /* A failed safe-output action must not masquerade as a successful stop. */
    CHECK(efw_app_prepare(&app, safe_platform) == EFW_OK);
    CHECK(efw_app_start(&app) == EFW_OK);
    safe_output_calls = 0u;
    safe_output_result = EFW_ERR_IO;
    CHECK(efw_app_stop(&app) == EFW_ERR_IO);
    CHECK(efw_app_prepare(&other, efw_platform_host_init) == EFW_ERR_BUSY);
    CHECK(efw_app_stop(&app) == EFW_ERR_IO);
    CHECK(safe_output_calls == 2u);
    safe_output_result = EFW_OK;
    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(safe_output_calls == 3u);
    return 0;
}

static int test_ownership(void)
{
    uint32_t epoch;
    CHECK(reset() == 0);
    CHECK(setup() == 0);
    epoch = efw_lifecycle_get_epoch();
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_ERR_BUSY);
    CHECK(efw_app_prepare(&other, efw_platform_host_init) == EFW_ERR_BUSY);
    CHECK(efw_lifecycle_get_epoch() == epoch);
    CHECK(efw_app_add_module(&other, &provider, &provider_handle) == EFW_ERR_NOT_READY);
    CHECK(efw_app_add_dependency(&other, consumer_handle, provider_handle) == EFW_ERR_NOT_READY);
    efw_platform_host_set_isr(true);
    CHECK(efw_app_start(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_add_module(&app, &provider, &provider_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_stop(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_prepare(&other, efw_platform_host_init) == EFW_ERR_INVALID_STATE);
    efw_platform_host_set_isr(false);
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_app_start(&app) == EFW_ERR_NOT_READY);
    CHECK(efw_app_step(&app) == EFW_ERR_NOT_READY);
    CHECK(efw_app_stop(&app) == EFW_ERR_NOT_READY);
    CHECK(efw_app_prepare(&other, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_add_dependency(&other, consumer_handle, provider_handle) == EFW_ERR_NOT_FOUND);
    CHECK(efw_app_stop(&other) == EFW_OK);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    if (strcmp(argv[1], "lifecycle") == 0) return test_lifecycle();
    if (strcmp(argv[1], "configuration") == 0) return test_configuration();
    if (strcmp(argv[1], "failures") == 0) return test_failures();
    if (strcmp(argv[1], "ownership") == 0) return test_ownership();
    return 1;
}
