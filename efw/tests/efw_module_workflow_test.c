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

static efw_status_t init_result;
static efw_status_t start_result;
static unsigned init_calls[4];
static unsigned start_calls[4];
static unsigned log_ids[16];
static size_t log_count;
static unsigned ids[] = { 0u, 1u, 2u, 3u };

static efw_status_t initialize(void *ctx)
{
    unsigned id = *(unsigned *)ctx;
    ++init_calls[id];
    return id == 0u ? init_result : EFW_OK;
}

static efw_status_t start(void *ctx)
{
    unsigned id = *(unsigned *)ctx;
    ++start_calls[id];
    return id == 0u ? start_result : EFW_OK;
}

static efw_status_t poll(void *ctx)
{
    if (log_count >= sizeof(log_ids) / sizeof(log_ids[0])) return EFW_ERR_FULL;
    log_ids[log_count++] = *(unsigned *)ctx;
    return EFW_OK;
}

static const efw_module_config_t schedule = { .period_ms = 10u };
static const efw_module_config_t slower_schedule = { .period_ms = 20u };
static const efw_module_ops_t provider = {
    .name = "provider", .type = EFW_MODULE_SERVICE, .priority = 20u,
    .ctx = &ids[0], .init = initialize, .start = start, .poll = poll
};
static const efw_module_ops_t consumer = {
    .name = "consumer", .type = EFW_MODULE_APP, .priority = 0u,
    .ctx = &ids[1], .init = initialize, .start = start, .poll = poll
};
static const efw_module_ops_t downstream = {
    .name = "downstream", .type = EFW_MODULE_APP, .priority = 0u,
    .ctx = &ids[2], .init = initialize, .start = start, .poll = poll
};
static const efw_module_ops_t independent = {
    .name = "independent", .type = EFW_MODULE_APP,
    .ctx = &ids[3], .init = initialize, .start = start, .poll = poll
};
static const efw_module_ops_t scheduled = {
    .name = "scheduled", .type = EFW_MODULE_APP,
    .ctx = &ids[0], .init = initialize, .start = start, .poll = poll,
    .config = { .period_ms = 10u }
};

static int reset(void)
{
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    init_result = EFW_OK;
    start_result = EFW_OK;
    memset(init_calls, 0, sizeof(init_calls));
    memset(start_calls, 0, sizeof(start_calls));
    log_count = 0u;
    return 0;
}

static int test_schedule(void)
{
    static const efw_scheduler_task_descriptor_t conflicting_task = {
        .name = "scheduled", .fn = poll, .ctx = &ids[3],
        .config = { .period_ms = 10u }
    };
    efw_scheduler_handle_t handle;
    efw_scheduler_handle_t duplicate;
    efw_module_handle_t module_handle;
    const efw_scheduler_slot_t *slot;
    efw_module_lifecycle_state_t state;

    CHECK(reset() == 0);
    CHECK(efw_module_register(&scheduled) == EFW_OK);
    CHECK(efw_module_get_handle(scheduled.name, &module_handle) == EFW_OK);
    CHECK(efw_scheduler_task_count() == 0u);
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(efw_scheduler_task_count() == 1u);
    CHECK(efw_module_get_scheduler_task_handle(scheduled.name, &handle) == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(handle, &slot) == EFW_OK);
    CHECK(slot->active && slot->def.config.period_ms == 10u);
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(start_calls[0] == 1u);
    CHECK(efw_module_register_scheduler_task(scheduled.name, 0, &duplicate) == EFW_ERR_ALREADY_EXISTS);
    CHECK(duplicate == 0u);
    CHECK(efw_module_poll(scheduled.name) == EFW_ERR_BUSY);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(log_count == 1u);
    CHECK(efw_module_stop_all() == EFW_OK);
    CHECK(efw_scheduler_tick(20u) == EFW_OK);
    CHECK(log_count == 1u);

    CHECK(reset() == 0);
    CHECK(efw_module_register(&scheduled) == EFW_OK);
    CHECK(efw_module_get_handle(scheduled.name, &module_handle) == EFW_OK);
    CHECK(efw_module_register_scheduler_task(scheduled.name, &slower_schedule, &handle) == EFW_OK);
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(handle, &slot) == EFW_OK);
    CHECK(slot->def.config.period_ms == 20u);

    CHECK(reset() == 0);
    CHECK(efw_module_register(&scheduled) == EFW_OK);
    CHECK(efw_module_get_handle(scheduled.name, &module_handle) == EFW_OK);
    CHECK(efw_module_init_all() == EFW_OK);
    start_result = EFW_ERR_IO;
    CHECK(efw_module_start_all() == EFW_ERR_IO);
    CHECK(efw_module_get_state_handle(module_handle, &state) == EFW_OK);
    CHECK(state == EFW_MODULE_STATE_INITIALIZED);
    CHECK(efw_module_get_scheduler_task_handle(scheduled.name, &handle) == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(handle, &slot) == EFW_OK);
    CHECK(!slot->active);
    CHECK(efw_scheduler_tick(10u) == EFW_OK);
    CHECK(log_count == 0u);
    start_result = EFW_OK;
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(efw_scheduler_task_count() == 1u);

    CHECK(reset() == 0);
    CHECK(efw_scheduler_register_descriptor(&conflicting_task) == EFW_OK);
    CHECK(efw_module_register(&scheduled) == EFW_OK);
    CHECK(efw_module_get_handle(scheduled.name, &module_handle) == EFW_OK);
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(efw_module_start_all() == EFW_ERR_ALREADY_EXISTS);
    CHECK(start_calls[0] == 0u);
    CHECK(efw_module_get_state_handle(module_handle, &state) == EFW_OK);
    CHECK(state == EFW_MODULE_STATE_INITIALIZED);
    CHECK(efw_dependency_count() == 0u);
    CHECK(efw_scheduler_unregister(scheduled.name) == EFW_OK);
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(efw_scheduler_task_count() == 1u);

    /* Frozen startup is supported when the bridge was configured explicitly. */
    CHECK(reset() == 0);
    CHECK(efw_module_register(&scheduled) == EFW_OK);
    CHECK(efw_module_get_handle(scheduled.name, &module_handle) == EFW_OK);
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(efw_module_register_scheduler_task(scheduled.name, 0, &handle) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(log_count == 1u);
    return 0;
}

static int test_failures(void)
{
    efw_module_handle_t handle;
    efw_module_lifecycle_state_t state;

    CHECK(reset() == 0);
    CHECK(efw_module_register(&consumer) == EFW_OK);
    CHECK(efw_module_register(&downstream) == EFW_OK);
    CHECK(efw_module_register(&provider) == EFW_OK);
    CHECK(efw_module_register(&independent) == EFW_OK);
    CHECK(efw_module_add_dependency(consumer.name, provider.name) == EFW_OK);
    CHECK(efw_module_add_dependency(downstream.name, consumer.name) == EFW_OK);
    CHECK(efw_module_get_handle(consumer.name, &handle) == EFW_OK);
    CHECK(efw_module_init(consumer.name) == EFW_ERR_NOT_READY);
    CHECK(efw_module_init_handle(handle) == EFW_ERR_NOT_READY);
    init_result = EFW_ERR_IO;
    CHECK(efw_module_init_all() == EFW_ERR_IO);
    CHECK(init_calls[0] == 1u && init_calls[1] == 0u && init_calls[2] == 0u);
    CHECK(init_calls[3] == 1u);
    CHECK(efw_module_get_state_handle(handle, &state) == EFW_OK);
    CHECK(state == EFW_MODULE_STATE_REGISTERED);
    init_result = EFW_OK;
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(init_calls[0] == 2u && init_calls[1] == 1u && init_calls[2] == 1u);
    CHECK(efw_module_start(consumer.name) == EFW_ERR_NOT_READY);
    CHECK(efw_module_start_handle(handle) == EFW_ERR_NOT_READY);
    start_result = EFW_ERR_IO;
    CHECK(efw_module_start_all() == EFW_ERR_IO);
    CHECK(start_calls[0] == 1u && start_calls[1] == 0u && start_calls[2] == 0u);
    CHECK(start_calls[3] == 1u);
    CHECK(efw_module_get_state_handle(handle, &state) == EFW_OK);
    CHECK(state == EFW_MODULE_STATE_INITIALIZED);
    start_result = EFW_OK;
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(start_calls[0] == 2u && start_calls[1] == 1u && start_calls[2] == 1u);
    return 0;
}

static int test_order(void)
{
    static const efw_scheduler_task_descriptor_t direct = {
        .name = "direct", .fn = poll, .ctx = &ids[3],
        .config = { .period_ms = 10u }
    };
    efw_scheduler_handle_t handle;
    efw_scheduler_handle_t original;

    for (unsigned reverse = 0u; reverse < 2u; ++reverse) {
        CHECK(reset() == 0);
        CHECK(efw_module_register(&consumer) == EFW_OK);
        CHECK(efw_module_register(&provider) == EFW_OK);
        CHECK(efw_module_register_scheduler_task(reverse ? provider.name : consumer.name,
                                                  &schedule, &original) == EFW_OK);
        CHECK(efw_module_register_scheduler_task(reverse ? consumer.name : provider.name,
                                                  &schedule, &handle) == EFW_OK);
        /* Dependencies may be added/removed after bridge registration. */
        CHECK(efw_module_add_dependency(consumer.name, provider.name) == EFW_OK);
        CHECK(efw_module_init_all() == EFW_OK);
        CHECK(efw_module_start_all() == EFW_OK);
        CHECK(efw_module_get_scheduler_task_handle(reverse ? provider.name : consumer.name,
                                                    &handle) == EFW_OK);
        CHECK(handle == original);
        CHECK(efw_scheduler_tick(0u) == EFW_OK);
        CHECK(log_count == 2u && log_ids[0] == 0u && log_ids[1] == 1u);
        log_count = 0u;
        efw_platform_host_set_isr(true);
        CHECK(efw_scheduler_tick(10u) == EFW_OK);
        efw_platform_host_set_isr(false);
        CHECK(log_count == 2u && log_ids[0] == 0u && log_ids[1] == 1u);
        CHECK(efw_module_remove_dependency(consumer.name, provider.name) == EFW_OK);
        log_count = 0u;
        CHECK(efw_scheduler_tick(10u) == EFW_OK);
        CHECK(log_count == 2u && log_ids[0] == 1u && log_ids[1] == 0u);
    }

    CHECK(reset() == 0);
    CHECK(efw_module_register(&consumer) == EFW_OK);
    CHECK(efw_module_register(&downstream) == EFW_OK);
    CHECK(efw_module_register(&provider) == EFW_OK);
    CHECK(efw_module_add_dependency(consumer.name, provider.name) == EFW_OK);
    CHECK(efw_module_add_dependency(downstream.name, consumer.name) == EFW_OK);
    /* Unscheduled intermediate nodes must not hide a transitive dependency. */
    CHECK(efw_module_register_scheduler_task(downstream.name, &schedule, &handle) == EFW_OK);
    CHECK(efw_module_register_scheduler_task(provider.name, &slower_schedule, &handle) == EFW_OK);
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(log_count == 2u && log_ids[0] == 0u && log_ids[1] == 2u);
    log_count = 0u;
    CHECK(efw_scheduler_tick(10u) == EFW_OK);
    CHECK(log_count == 1u && log_ids[0] == 2u);
    log_count = 0u;
    CHECK(efw_scheduler_tick(10u) == EFW_OK);
    CHECK(log_count == 2u && log_ids[0] == 0u && log_ids[1] == 2u);

    /* Reordering bridges must not move an unrelated direct task's position. */
    CHECK(reset() == 0);
    CHECK(efw_module_register(&consumer) == EFW_OK);
    CHECK(efw_module_register(&provider) == EFW_OK);
    CHECK(efw_module_register_scheduler_task(consumer.name, &schedule, &handle) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor_at(&direct, 0u) == EFW_OK);
    CHECK(efw_module_add_dependency(consumer.name, provider.name) == EFW_OK);
    CHECK(efw_module_register_scheduler_task(provider.name, &schedule, &handle) == EFW_OK);
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(log_count == 3u && log_ids[0] == 0u && log_ids[1] == 3u && log_ids[2] == 1u);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    if (strcmp(argv[1], "schedule") == 0) return test_schedule();
    if (strcmp(argv[1], "failures") == 0) return test_failures();
    if (strcmp(argv[1], "order") == 0) return test_order();
    return 1;
}
