#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/registry.h"
#include "internal/scheduler.h"
#include "efw/logic.h"
#include "efw/platform/host.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t module_low_calls;
static uint32_t module_high_calls;
static uint32_t module_top_calls;
static uint32_t state_tick_calls;
static uint32_t module_fault_calls;
static efw_status_t module_fault_status;
static uint8_t module_fault_phase;
static uint32_t stop_failure_calls;
static uint32_t reentrant_poll_calls;
static efw_status_t reentrant_nested_status;
static efw_status_t reentrant_nested_all_status;
static efw_status_t lifecycle_guard_init_nested_status;
static efw_status_t lifecycle_guard_start_nested_status;
static efw_status_t lifecycle_guard_bridge_status;
static uint32_t module_enumerate_runs;
static uint32_t sm_enumerate_runs;
static efw_status_t module_enumerate_unregister_status;
static efw_status_t sm_enumerate_unregister_status;

static efw_status_t module_count(void *ctx)
{
    uint32_t *calls = (uint32_t *)ctx;
    ++(*calls);
    return EFW_OK;
}

static efw_status_t state_tick(void *ctx)
{
    (void)ctx;
    ++state_tick_calls;
    return EFW_OK;
}

static efw_status_t state_enter_fails(void *ctx)
{
    (void)ctx;
    return EFW_ERR_IO;
}

static void module_fault(const char *phase, efw_status_t status, void *ctx)
{
    (void)ctx;
    ++module_fault_calls;
    module_fault_status = status;
    module_fault_phase = (phase && phase[0] == 'i') ? 1u : 0u;
}

static efw_status_t stop_failure(void *ctx)
{
    (void)ctx;
    ++stop_failure_calls;
    return EFW_ERR_IO;
}

static efw_status_t reentrant_poll(void *ctx)
{
    (void)ctx;
    ++reentrant_poll_calls;
    if (reentrant_poll_calls == 1u) {
        reentrant_nested_status = efw_module_poll("reentrant_module");
        reentrant_nested_all_status = efw_module_poll_all();
    }
    return EFW_OK;
}

static efw_status_t lifecycle_guard_init(void *ctx)
{
    (void)ctx;
    lifecycle_guard_init_nested_status = efw_module_start("lifecycle_guard_module");
#if EFW_ENABLE_SCHEDULER
    {
        static const efw_module_config_t schedule = {
            10u, 0u, 0u,
            EFW_MODULE_CRITICALITY_NORMAL,
            EFW_MODULE_OVERRUN_RECORD,
            EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        };
        efw_scheduler_handle_t handle = 0u;
        lifecycle_guard_bridge_status = efw_module_register_scheduler_task(
            "lifecycle_guard_module", &schedule, &handle);
    }
#else
    lifecycle_guard_bridge_status = EFW_OK;
#endif
    return EFW_OK;
}

static efw_status_t lifecycle_guard_start(void *ctx)
{
    (void)ctx;
    lifecycle_guard_start_nested_status = efw_module_stop("lifecycle_guard_module");
    return EFW_OK;
}

static void module_enumerate_callback(const efw_module_ops_t *ops, void *user)
{
    (void)user;
    ++module_enumerate_runs;
    module_enumerate_unregister_status = efw_module_unregister(ops->name);
}

static void sm_enumerate_callback(efw_sm_context_t *ctx, void *user)
{
    (void)user;
    ++sm_enumerate_runs;
    sm_enumerate_unregister_status = efw_sm_unregister(ctx->name);
}

static const efw_module_ops_t fault_module = {
    .name = "fault_module",
    .type = EFW_MODULE_APP,
    .priority = 2u,
    .ctx = 0,
    .init = state_enter_fails,
    .start = 0,
    .stop = 0,
    .poll = 0,
#if EFW_ENABLE_SCHEDULER
    .config = { 0 },
#endif
    .fault = module_fault
};

static const efw_module_ops_t stop_failure_module = {
    .name = "stop_failure_module",
    .type = EFW_MODULE_APP,
    .priority = 3u,
    .stop = stop_failure,
#if EFW_ENABLE_SCHEDULER
    .config = {
        10u, 0u, 0u,
        EFW_MODULE_CRITICALITY_NORMAL,
        EFW_MODULE_OVERRUN_RECORD,
        EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
    },
#endif
    .fault = 0
};

static const efw_module_ops_t reentrant_module = {
    .name = "reentrant_module",
    .type = EFW_MODULE_SERVICE,
    .priority = 3u,
    .ctx = 0,
    .init = 0,
    .start = 0,
    .stop = 0,
    .poll = reentrant_poll,
#if EFW_ENABLE_SCHEDULER
    .config = { 0 },
#endif
    .fault = 0
};

static const efw_module_ops_t lifecycle_guard_module = {
    .name = "lifecycle_guard_module",
    .type = EFW_MODULE_SERVICE,
    .priority = 3u,
    .ctx = 0,
    .init = lifecycle_guard_init,
    .start = lifecycle_guard_start,
    .stop = 0,
    .poll = 0,
#if EFW_ENABLE_SCHEDULER
    .config = { 0 },
#endif
    .fault = 0
};

#if EFW_ENABLE_SCHEDULER
static const efw_module_ops_t scheduler_reset_module = {
    .name = "scheduler_reset_module",
    .type = EFW_MODULE_SERVICE,
    .priority = 4u,
    .config = {
        10u, 0u, 0u,
        EFW_MODULE_CRITICALITY_NORMAL,
        EFW_MODULE_OVERRUN_RECORD,
        EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
    }
};
#endif

static const efw_module_ops_t module_low = {
    .name = "handle_module_low", .type = EFW_MODULE_APP, .priority = 20u,
    .ctx = &module_low_calls,
    .init = module_count, .start = module_count,
    .stop = module_count, .poll = module_count,
    .config = { 0 }
};

static const efw_module_ops_t module_top = {
    .name = "handle_module_top", .type = EFW_MODULE_SERVICE, .priority = 0u,
    .ctx = &module_top_calls,
    .init = module_count, .start = module_count,
    .stop = module_count, .poll = module_count,
    .config = { 0 }
};

static const efw_module_config_t module_high_schedule = {
    10u, 0u, 0u,
    EFW_MODULE_CRITICALITY_NORMAL,
    EFW_MODULE_OVERRUN_RECORD,
    EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
};

static const efw_module_ops_t module_high = {
    .name = "handle_module_high", .type = EFW_MODULE_SERVICE, .priority = 1u,
    .ctx = &module_high_calls,
    .init = module_count, .start = module_count,
    .stop = module_count, .poll = module_count,
    .config = {
        10u, 0u, 0u,
        EFW_MODULE_CRITICALITY_NORMAL,
        EFW_MODULE_OVERRUN_RECORD,
        EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
    }
};

static const efw_state_def_t state_idle = {
    "idle", 0, 0, state_tick, 0
};

static const efw_state_def_t state_run = {
    "run", 0, 0, state_tick, 0
};

static const efw_state_def_t state_fail = {
    "fail", 0, state_enter_fails, 0, 0
};

int main(void)
{
    static efw_sm_context_t primary_sm;
    static efw_sm_context_t secondary_sm;
    static efw_sm_context_t uninitialized_sm = { 0, 0, 0, 0, 0, 0 };
    static const efw_sm_transition_t transitions[] = {
        { &state_idle, &state_run, 0, 0, 0u, 1u }
    };
    static const efw_sm_transition_t invalid_transitions[] = {
        { &state_idle, 0, 0, 0, 0u, 1u }
    };
    efw_module_handle_t low_handle;
    efw_module_handle_t high_handle;
    efw_scheduler_handle_t high_task_handle;
    efw_scheduler_handle_t bound_task_handle;
    efw_scheduler_handle_t missing_policy_handle;
    efw_module_handle_t stale_module_handle;
    efw_sm_handle_t primary_handle;
    efw_sm_handle_t secondary_handle;
    efw_sm_handle_t stale_sm_handle;
    efw_sm_handle_t forbidden_sm_handle;
    const efw_module_ops_t *module_out;
    efw_module_lifecycle_state_t module_state;
    const efw_scheduler_slot_t *scheduler_out;
    efw_sm_context_t *sm_out;
    const efw_state_def_t *state_out;
    const char *state_name;
    uint32_t elapsed;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    uninitialized_sm.name = "uninitialized";
    efw_platform_host_set_isr(true);
    CHECK(efw_module_register(&module_low) == EFW_ERR_INVALID_STATE);
    CHECK(efw_sm_register(&uninitialized_sm) == EFW_ERR_INVALID_STATE);
    CHECK(efw_module_get(module_low.name, &module_out) == EFW_ERR_INVALID_STATE);
    CHECK(module_out == 0);
    CHECK(efw_sm_get(uninitialized_sm.name, &sm_out) == EFW_ERR_INVALID_STATE);
    CHECK(sm_out == 0);
    efw_platform_host_set_isr(false);
    module_fault_calls = 0u;
    module_fault_status = EFW_OK;
    module_fault_phase = 0u;
    CHECK(efw_module_register(&fault_module) == EFW_OK);
    CHECK(efw_module_registry_init() == EFW_ERR_BUSY);
    CHECK(efw_module_init(fault_module.name) == EFW_ERR_IO);
    CHECK(module_fault_calls == 1u);
    CHECK(module_fault_status == EFW_ERR_IO);
    CHECK(module_fault_phase == 1u);
    CHECK(efw_module_unregister(fault_module.name) == EFW_OK);
    CHECK(efw_module_registry_init() == EFW_OK);
    reentrant_poll_calls = 0u;
    reentrant_nested_status = EFW_OK;
    reentrant_nested_all_status = EFW_OK;
    CHECK(efw_module_register(&reentrant_module) == EFW_OK);
    CHECK(efw_module_init(reentrant_module.name) == EFW_OK);
    CHECK(efw_module_start(reentrant_module.name) == EFW_OK);
    CHECK(efw_module_poll(reentrant_module.name) == EFW_OK);
    CHECK(reentrant_poll_calls == 1u);
    CHECK(reentrant_nested_status == EFW_ERR_BUSY);
    CHECK(reentrant_nested_all_status == EFW_ERR_BUSY);
    CHECK(efw_module_unregister(reentrant_module.name) == EFW_OK);
    lifecycle_guard_init_nested_status = EFW_OK;
    lifecycle_guard_start_nested_status = EFW_OK;
    lifecycle_guard_bridge_status = EFW_OK;
    CHECK(efw_module_register(&lifecycle_guard_module) == EFW_OK);
    CHECK(efw_module_init(lifecycle_guard_module.name) == EFW_OK);
    CHECK(lifecycle_guard_init_nested_status == EFW_ERR_BUSY);
#if EFW_ENABLE_SCHEDULER
    CHECK(lifecycle_guard_bridge_status == EFW_ERR_BUSY);
#endif
    CHECK(efw_module_get_state(lifecycle_guard_module.name, &module_state) == EFW_OK);
    CHECK(module_state == EFW_MODULE_STATE_INITIALIZED);
    CHECK(efw_module_start(lifecycle_guard_module.name) == EFW_OK);
    CHECK(lifecycle_guard_start_nested_status == EFW_ERR_BUSY);
    CHECK(efw_module_get_state(lifecycle_guard_module.name, &module_state) == EFW_OK);
    CHECK(module_state == EFW_MODULE_STATE_STARTED);
    CHECK(efw_module_stop(lifecycle_guard_module.name) == EFW_OK);
    CHECK(efw_module_unregister(lifecycle_guard_module.name) == EFW_OK);
    stop_failure_calls = 0u;
    CHECK(efw_module_register(&stop_failure_module) == EFW_OK);
#if EFW_ENABLE_SCHEDULER
    {
        efw_scheduler_handle_t stop_failure_handle;
        const efw_scheduler_slot_t *stop_failure_slot;

        CHECK(efw_module_init(stop_failure_module.name) == EFW_OK);
        CHECK(efw_module_start(stop_failure_module.name) == EFW_OK);
        CHECK(efw_module_get_scheduler_task_handle(stop_failure_module.name,
                                                    &stop_failure_handle) == EFW_OK);
        CHECK(efw_module_stop(stop_failure_module.name) == EFW_ERR_IO);
        CHECK(stop_failure_calls == 1u);
        CHECK(efw_scheduler_get_by_handle(stop_failure_handle, &stop_failure_slot) == EFW_OK);
        CHECK(stop_failure_slot->active == 1u);
        CHECK(efw_module_get_state(stop_failure_module.name, &module_state) == EFW_OK);
        CHECK(module_state == EFW_MODULE_STATE_STARTED);
        CHECK(efw_scheduler_pause_handle(stop_failure_handle) == EFW_OK);
        CHECK(efw_module_stop(stop_failure_module.name) == EFW_ERR_IO);
        CHECK(stop_failure_calls == 2u);
        CHECK(efw_scheduler_get_by_handle(stop_failure_handle, &stop_failure_slot) == EFW_OK);
        CHECK(stop_failure_slot->active == 0u);
        CHECK(efw_module_unregister_scheduler_task(stop_failure_module.name) == EFW_OK);
    }
#endif
    CHECK(efw_module_unregister(stop_failure_module.name) == EFW_OK);
#if EFW_ENABLE_SCHEDULER
    {
        efw_scheduler_handle_t reset_handle;

        CHECK(efw_module_register(&scheduler_reset_module) == EFW_OK);
        CHECK(efw_module_register_scheduler_task(scheduler_reset_module.name,
                                                  0, &reset_handle) == EFW_OK);
        CHECK(efw_dependency_count() == 1u);
        CHECK(efw_dependency_has_edge(EFW_DEPENDENCY_SCHEDULER,
                                      scheduler_reset_module.name,
                                      EFW_DEPENDENCY_MODULE,
                                      scheduler_reset_module.name));
        CHECK(efw_scheduler_init() == EFW_OK);
        CHECK(efw_scheduler_task_count() == 0u);
        CHECK(efw_dependency_count() == 0u);
        CHECK(efw_module_get_scheduler_task_handle(scheduler_reset_module.name,
                                                   &reset_handle) == EFW_ERR_NOT_FOUND);
        CHECK(efw_module_unregister(scheduler_reset_module.name) == EFW_OK);
    }
#endif
    CHECK(efw_sm_register(&uninitialized_sm) == EFW_ERR_INVALID);
    CHECK(efw_sm_init(&uninitialized_sm, "invalid", &state_idle,
                     invalid_transitions, 1u) == EFW_ERR_INVALID);
    CHECK(efw_sm_get(0, &sm_out) == EFW_ERR_INVALID);
    CHECK(efw_sm_get("missing", 0) == EFW_ERR_INVALID);
    CHECK(efw_module_register(&module_low) == EFW_OK);
    CHECK(efw_module_register(&module_high) == EFW_OK);
    CHECK(efw_module_register_scheduler_task(module_low.name, 0,
                                              &missing_policy_handle) == EFW_ERR_INVALID);
    CHECK(missing_policy_handle == 0u);
    CHECK(efw_module_get_handle(module_low.name, &low_handle) == EFW_OK);
    CHECK(efw_module_get_handle(module_high.name, &high_handle) == EFW_OK);
    CHECK(efw_module_get_by_handle(low_handle, &module_out) == EFW_OK);
    CHECK(module_out == &module_low);
    CHECK(efw_module_get_by_handle(high_handle, &module_out) == EFW_OK);
    CHECK(module_out == &module_high);
    CHECK(efw_module_start_handle(high_handle) == EFW_ERR_NOT_READY);
    CHECK(efw_module_poll_handle(low_handle) == EFW_ERR_NOT_READY);
    CHECK(efw_module_get_state(module_low.name, 0) == EFW_ERR_INVALID);
    CHECK(efw_module_get_state(module_low.name, &module_state) == EFW_OK);
    CHECK(module_state == EFW_MODULE_STATE_REGISTERED);
    CHECK(efw_module_init_handle(low_handle) == EFW_OK);
    CHECK(efw_module_init_handle(low_handle) == EFW_OK);
    CHECK(efw_module_get_state_handle(low_handle, &module_state) == EFW_OK);
    CHECK(module_state == EFW_MODULE_STATE_INITIALIZED);
    CHECK(efw_module_start_handle(low_handle) == EFW_OK);
    CHECK(efw_module_start_handle(low_handle) == EFW_OK);
    CHECK(efw_module_get_state_handle(low_handle, &module_state) == EFW_OK);
    CHECK(module_state == EFW_MODULE_STATE_STARTED);
    CHECK(efw_module_poll_handle(low_handle) == EFW_OK);
    CHECK(efw_module_init_handle(high_handle) == EFW_OK);
    CHECK(efw_module_register_scheduler_task(module_high.name,
                                              0,
                                              &high_task_handle) == EFW_OK);
    CHECK(high_task_handle != 0u);
    CHECK(efw_module_get_scheduler_task_handle(module_high.name,
                                               &bound_task_handle) == EFW_OK);
    CHECK(bound_task_handle == high_task_handle);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_OK);
    CHECK(scheduler_out->active == 0u);
    CHECK(scheduler_out->def.period_ms == module_high_schedule.period_ms);
    CHECK(scheduler_out->def.criticality == module_high_schedule.criticality);
    CHECK(efw_module_poll_handle(high_handle) == EFW_ERR_NOT_READY);
    CHECK(efw_module_register_scheduler_task(module_high.name, 0,
                                              &missing_policy_handle) == EFW_ERR_ALREADY_EXISTS);
    CHECK(missing_policy_handle == 0u);
    CHECK(efw_scheduler_tick(10u) == EFW_OK);
    CHECK(module_high_calls == 1u);
    CHECK(efw_module_start_handle(high_handle) == EFW_OK);
    CHECK(efw_module_start_handle(high_handle) == EFW_OK);
    CHECK(efw_module_poll_handle(high_handle) == EFW_ERR_BUSY);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_OK);
    CHECK(scheduler_out->active == 1u);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(module_high_calls == 3u);
    {
        uint32_t high_calls_before_poll_all = module_high_calls;
        CHECK(efw_module_poll_all() == EFW_OK);
        CHECK(module_high_calls == high_calls_before_poll_all);
    }
    CHECK(efw_module_unregister(module_high.name) == EFW_ERR_BUSY);
    CHECK(efw_module_unregister_scheduler_task(module_high.name) == EFW_OK);
    CHECK(efw_module_get_scheduler_task_handle(module_high.name,
                                               &bound_task_handle) == EFW_ERR_NOT_FOUND);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_module_register_scheduler_task(module_high.name,
                                              &module_high_schedule,
                                              &high_task_handle) == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_OK);
    CHECK(scheduler_out->active == 1u);

    CHECK(efw_scheduler_unregister(module_high.name) == EFW_OK);
    CHECK(efw_module_get_scheduler_task_handle(module_high.name,
                                               &bound_task_handle) == EFW_ERR_NOT_FOUND);
    CHECK(efw_module_register_scheduler_task(module_high.name,
                                              &module_high_schedule,
                                              &high_task_handle) == EFW_OK);
    CHECK(efw_module_get_scheduler_task_handle(module_high.name,
                                               &bound_task_handle) == EFW_OK);
    CHECK(bound_task_handle == high_task_handle);

    CHECK(efw_module_register(&module_top) == EFW_OK);
    CHECK(efw_module_get_scheduler_task_handle(module_high.name,
                                               &bound_task_handle) == EFW_OK);
    CHECK(bound_task_handle == high_task_handle);
    CHECK(efw_module_unregister_scheduler_task(module_high.name) == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_module_register_scheduler_task(module_high.name, 0,
                                              &high_task_handle) == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_OK);
    CHECK(scheduler_out->def.period_ms == module_high_schedule.period_ms);

    CHECK(efw_sm_init(&primary_sm, "handle_sm_primary", &state_idle,
                      transitions, 1u) == EFW_OK);
    CHECK(efw_sm_init(&secondary_sm, "handle_sm_secondary", &state_idle,
                      0, 0u) == EFW_OK);
    CHECK(efw_sm_register(&primary_sm) == EFW_OK);
    CHECK(efw_sm_register(&secondary_sm) == EFW_OK);
    CHECK(efw_sm_get_handle(primary_sm.name, &primary_handle) == EFW_OK);
    CHECK(efw_sm_get_handle(secondary_sm.name, &secondary_handle) == EFW_OK);
    CHECK(efw_sm_get_by_handle(primary_handle, &sm_out) == EFW_OK);
    CHECK(sm_out == &primary_sm);
    CHECK(efw_sm_get_by_handle(secondary_handle, &sm_out) == EFW_OK);
    CHECK(sm_out == &secondary_sm);

    module_enumerate_runs = 0u;
    module_enumerate_unregister_status = EFW_OK;
    efw_module_enumerate(module_enumerate_callback, 0);
    CHECK(module_enumerate_runs == 3u);
    CHECK(module_enumerate_unregister_status == EFW_ERR_BUSY);
    CHECK(efw_module_count() == 3u);
    sm_enumerate_runs = 0u;
    sm_enumerate_unregister_status = EFW_OK;
    efw_sm_enumerate(sm_enumerate_callback, 0);
    CHECK(sm_enumerate_runs == 2u);
    CHECK(sm_enumerate_unregister_status == EFW_ERR_BUSY);
    CHECK(efw_sm_count() == 2u);
    CHECK(efw_sm_get_by_handle(low_handle, &sm_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_module_get_by_handle(primary_handle, &module_out) == EFW_ERR_INVALID_HANDLE);

    CHECK(efw_sm_set_transitions_handle(primary_handle, transitions, 1u) == EFW_OK);
    CHECK(efw_sm_set_transitions_handle(primary_handle, invalid_transitions, 1u) == EFW_ERR_INVALID);
    CHECK(efw_sm_set_elapsed_handle(primary_handle, 100u) == EFW_OK);
    CHECK(efw_sm_time_in_state_handle(primary_handle, &elapsed) == EFW_OK);
    CHECK(elapsed == 100u);
    CHECK(efw_sm_transition_to_handle(primary_handle, &state_run) == EFW_OK);
    CHECK(efw_sm_transition_to_handle(primary_handle, &state_fail) == EFW_ERR_IO);
    CHECK(efw_sm_current_state_handle(primary_handle, &state_name) == EFW_OK);
    CHECK(efw_name_eq(state_name, "run"));
    CHECK(efw_sm_current_def_handle(primary_handle, &state_out) == EFW_OK);
    CHECK(state_out == &state_run);
    CHECK(efw_sm_set_elapsed_handle(primary_handle, 150u) == EFW_OK);
    CHECK(efw_sm_time_in_state_handle(primary_handle, &elapsed) == EFW_OK);
    CHECK(elapsed == 50u);
    CHECK(efw_sm_tick_handle(primary_handle) == EFW_OK);

    CHECK(efw_sm_unregister(secondary_sm.name) == EFW_OK);
    stale_sm_handle = secondary_handle;
    CHECK(efw_sm_get_by_handle(stale_sm_handle, &sm_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_sm_get_by_handle(primary_handle, &sm_out) == EFW_OK);
    CHECK(sm_out == &primary_sm);

    CHECK(efw_module_unregister(module_low.name) == EFW_OK);
    stale_module_handle = low_handle;
    CHECK(efw_module_get_by_handle(stale_module_handle, &module_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_module_get_by_handle(high_handle, &module_out) == EFW_OK);
    CHECK(module_out == &module_high);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_module_get_handle(module_high.name, &low_handle) == EFW_ERR_FROZEN);
    CHECK(efw_sm_get_handle(primary_sm.name, &forbidden_sm_handle) == EFW_ERR_FROZEN);
    CHECK(efw_sm_set_transitions_handle(primary_handle, transitions, 1u) == EFW_ERR_FROZEN);
    CHECK(efw_module_poll_handle(high_handle) == EFW_ERR_BUSY);
    CHECK(efw_sm_set_elapsed_handle(primary_handle, 200u) == EFW_OK);
    CHECK(efw_sm_tick_handle(primary_handle) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_module_stop_handle(high_handle) == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_OK);
    CHECK(scheduler_out->active == 0u);
    CHECK(efw_sm_set_elapsed_handle(primary_handle, 250u) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_module_init_handle(high_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_module_start_handle(high_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_module_poll_handle(high_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_module_stop_all() == EFW_OK);
    CHECK(efw_module_get_state_handle(high_handle, &module_state) == EFW_OK);
    CHECK(module_state == EFW_MODULE_STATE_STOPPED);
    CHECK(efw_module_stop_handle(high_handle) == EFW_OK);
    CHECK(efw_sm_tick_handle(primary_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_sm_transition_to_handle(primary_handle, &state_idle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_sm_set_elapsed_handle(primary_handle, 300u) == EFW_ERR_INVALID_STATE);

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_module_get_by_handle(high_handle, &module_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_sm_get_by_handle(primary_handle, &sm_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_scheduler_get_by_handle(high_task_handle, &scheduler_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(module_low_calls > 0u && module_high_calls > 0u);
    CHECK(state_tick_calls > 0u);
    return 0;
}
