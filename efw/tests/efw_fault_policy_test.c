#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/scheduler.h"
#include "efw/platform/host.h"

#include <string.h>
#include <stdio.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            (void)fprintf(stderr, "check failed at line %d: %s\\n", __LINE__, #condition); \
            return 1; \
        } \
    } while (0)

static uint32_t fake_time_ms_value;
static uint32_t fake_action_calls;
static uint32_t callback_sequence;
static uint32_t action_sequence;
static uint32_t observer_sequence;
static efw_platform_fault_action_t fake_last_action;
static efw_status_t fake_action_status;

static uint8_t scheduler_observer_calls;
static efw_status_t scheduler_action_status;
static uint8_t module_observer_calls;
static uint8_t app_observer_calls;
static uint8_t app_step_observer_calls;
static efw_status_t app_last_fault_status;
static efw_status_t app_task_result;

static uint32_t fake_time_ms(void *user)
{
    (void)user;
    return fake_time_ms_value;
}

static uint32_t fake_time_us(void *user)
{
    (void)user;
    return fake_time_ms_value * 1000u;
}

static efw_platform_critical_state_t fake_critical_enter(void *user)
{
    (void)user;
    return 0u;
}

static void fake_critical_exit(void *user, efw_platform_critical_state_t state)
{
    (void)user;
    (void)state;
}

static void fake_memory_barrier(void *user)
{
    (void)user;
}

static bool fake_in_isr(void *user)
{
    (void)user;
    return false;
}

static efw_status_t fake_fault_action(efw_platform_fault_action_t action, void *user)
{
    (void)user;
    ++fake_action_calls;
    fake_last_action = action;
    action_sequence = ++callback_sequence;
    return fake_action_status;
}

static const efw_platform_ops_t fake_ops = {
    .time_ms = fake_time_ms,
    .time_us = fake_time_us,
    .critical_enter = fake_critical_enter,
    .critical_exit = fake_critical_exit,
    .memory_barrier = fake_memory_barrier,
    .in_isr = fake_in_isr,
    .user = 0,
    .fault_action = fake_fault_action
};

static efw_status_t failing_task(void *ctx)
{
    (void)ctx;
    return EFW_ERR_IO;
}

static void scheduler_fault_observer(const efw_scheduler_fault_event_t *event,
                                     void *user)
{
    (void)user;
    ++scheduler_observer_calls;
    scheduler_action_status = event->action_status;
    observer_sequence = ++callback_sequence;
}

static efw_status_t failing_module_init(void *ctx)
{
    (void)ctx;
    return EFW_ERR_IO;
}

static void module_fault_observer(const char *phase, efw_status_t status, void *ctx)
{
    (void)phase;
    (void)status;
    (void)ctx;
    ++module_observer_calls;
    observer_sequence = ++callback_sequence;
}

static efw_status_t app_failing_step(void)
{
    efw_status_t s = efw_platform_init(&fake_ops);
    return s == EFW_OK ? EFW_ERR_IO : s;
}

static efw_status_t fake_platform_ok(void)
{
    return efw_platform_init(&fake_ops);
}

static efw_status_t app_task(void *ctx)
{
    (void)ctx;
    return app_task_result;
}

static const efw_task_descriptor_t app_fault_task = {
    .name = "app_fault_task",
    .fn = app_task,
    .ctx = 0,
    .config = {
        .period_ms = 10u,
        .deadline_ms = 0u,
        .budget_us = 0u,
        .criticality = EFW_TASK_CRITICALITY_NORMAL,
        .overrun_policy = EFW_TASK_OVERRUN_RECORD,
        .callback_failure_policy = EFW_TASK_CALLBACK_FAILURE_FAIL_TICK
    }
};

static void app_fault_observer(const char *phase, efw_status_t status, void *user)
{
    (void)user;
    if (phase && strcmp(phase, "app.prepare") == 0) {
        ++app_observer_calls;
    }
    if (phase && strcmp(phase, "app.step") == 0) {
        ++app_step_observer_calls;
        app_last_fault_status = status;
    }
    observer_sequence = ++callback_sequence;
}

static void reset_fault_counters(void)
{
    fake_action_calls = 0u;
    callback_sequence = 0u;
    action_sequence = 0u;
    observer_sequence = 0u;
    fake_last_action = EFW_PLATFORM_FAULT_SAFE_STATE;
    fake_action_status = EFW_OK;
    scheduler_observer_calls = 0u;
    scheduler_action_status = EFW_OK;
    module_observer_calls = 0u;
    app_observer_calls = 0u;
    app_step_observer_calls = 0u;
    app_last_fault_status = EFW_OK;
    app_task_result = EFW_OK;
}

int main(void)
{
    static const efw_scheduler_task_descriptor_t failing_scheduler_task = {
        .name = "fault_policy_task",
        .fn = failing_task,
        .ctx = 0,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_module_ops_t failing_module = {
        .name = "fault_policy_module",
        .type = EFW_MODULE_SERVICE,
        .priority = 0u,
        .ctx = 0,
        .init = failing_module_init,
        .fault = module_fault_observer
    };
    static efw_app_t failing_app;
    static const efw_platform_fault_policy_t watchdog_policy = {
        EFW_PLATFORM_FAULT_WATCHDOG_TRIP, 1u
    };
    static const efw_platform_fault_policy_t safe_state_policy = {
        EFW_PLATFORM_FAULT_SAFE_STATE, 1u
    };
    static const efw_platform_fault_policy_t invalid_action_policy = {
        (efw_platform_fault_action_t)99, 1u
    };
    static const efw_scheduler_fault_policy_t scheduler_policy = {
        EFW_SCHEDULER_FAULT_CALLBACK_FAILURE,
        { EFW_PLATFORM_FAULT_WATCHDOG_TRIP, 1u }
    };
    static const efw_scheduler_fault_policy_t invalid_scheduler_policy = {
        0u,
        { EFW_PLATFORM_FAULT_SAFE_STATE, 1u }
    };
    efw_platform_fault_policy_t disabled_policy = {
        EFW_PLATFORM_FAULT_SAFE_STATE, 0u
    };

    reset_fault_counters();
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_apply_fault_policy(0) == EFW_OK);
    CHECK(efw_platform_apply_fault_policy(&disabled_policy) == EFW_OK);
    CHECK(fake_action_calls == 0u);
    CHECK(efw_platform_init(&fake_ops) == EFW_OK);
    CHECK(efw_platform_apply_fault_policy(&watchdog_policy) == EFW_OK);
    CHECK(fake_action_calls == 1u);
    CHECK(fake_last_action == EFW_PLATFORM_FAULT_WATCHDOG_TRIP);
    CHECK(efw_platform_apply_fault_policy(&invalid_action_policy) == EFW_ERR_INVALID);
    CHECK(fake_action_calls == 1u);
    disabled_policy.enabled = 2u;
    CHECK(efw_platform_apply_fault_policy(&disabled_policy) == EFW_ERR_INVALID);

    reset_fault_counters();
    fake_time_ms_value = 0u;
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_init(&fake_ops) == EFW_OK);
    CHECK(efw_scheduler_set_time_providers(fake_time_ms, 0, 0) == EFW_OK);
    CHECK(efw_scheduler_set_fault_policy(&invalid_scheduler_policy) == EFW_ERR_RANGE);
    CHECK(efw_scheduler_set_fault_policy(&scheduler_policy) == EFW_OK);
    CHECK(efw_scheduler_set_fault_handler(scheduler_fault_observer, 0) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&failing_scheduler_task) == EFW_OK);
    fake_time_ms_value = 10u;
    CHECK(efw_scheduler_tick(0u) == EFW_ERR_IO);
    CHECK(fake_action_calls == 1u);
    CHECK(fake_last_action == EFW_PLATFORM_FAULT_WATCHDOG_TRIP);
    CHECK(scheduler_observer_calls == 1u);
    CHECK(scheduler_action_status == EFW_OK);
    CHECK(action_sequence < observer_sequence);

    fake_action_status = EFW_ERR_UNSUPPORTED;
    fake_time_ms_value = 20u;
    CHECK(efw_scheduler_tick(0u) == EFW_ERR_IO);
    CHECK(fake_action_calls == 2u);
    CHECK(scheduler_observer_calls == 2u);
    CHECK(scheduler_action_status == EFW_ERR_UNSUPPORTED);
    CHECK(efw_scheduler_set_fault_policy(0) == EFW_OK);
    fake_time_ms_value = 30u;
    CHECK(efw_scheduler_tick(0u) == EFW_ERR_IO);
    CHECK(fake_action_calls == 2u);

    reset_fault_counters();
    fake_action_status = EFW_ERR_IO;
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_init(&fake_ops) == EFW_OK);
    CHECK(efw_module_set_fault_policy(&safe_state_policy) == EFW_OK);
    CHECK(efw_module_register(&failing_module) == EFW_OK);
    CHECK(efw_module_init(failing_module.name) == EFW_ERR_IO);
    CHECK(fake_action_calls == 1u);
    CHECK(fake_last_action == EFW_PLATFORM_FAULT_SAFE_STATE);
    CHECK(module_observer_calls == 1u);
    CHECK(action_sequence < observer_sequence);
    CHECK(efw_diag_last_error()->code == EFW_ERR_IO);

    reset_fault_counters();
    fake_action_status = EFW_OK;
    efw_app_set_fault_callback(app_fault_observer, 0);
    CHECK(efw_app_set_fault_policy(&safe_state_policy) == EFW_OK);
    CHECK(efw_app_prepare(&failing_app, app_failing_step) == EFW_ERR_IO);
    CHECK(fake_action_calls == 1u);
    CHECK(fake_last_action == EFW_PLATFORM_FAULT_SAFE_STATE);
    CHECK(app_observer_calls == 1u);
    CHECK(action_sequence < observer_sequence);

    /* Caller-usage errors are not runtime faults: a NULL app argument must
     * not fire the configured WATCHDOG/RESET action or its observer. */
    reset_fault_counters();
    CHECK(efw_app_prepare(0, app_failing_step) == EFW_ERR_INVALID);
    CHECK(fake_action_calls == 0u);
    CHECK(app_observer_calls == 0u);

    /* App-owned callback failures distinguish caller/contract errors from
     * runtime faults: INVALID is returned without escalation, while IO invokes
     * the configured action before the App observer. */
    reset_fault_counters();
    app_task_result = EFW_ERR_INVALID;
    fake_time_ms_value = 0u;
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_init(&fake_ops) == EFW_OK);
    efw_app_set_fault_callback(app_fault_observer, 0);
    CHECK(efw_app_set_fault_policy(&safe_state_policy) == EFW_OK);
    CHECK(efw_app_prepare(&failing_app, fake_platform_ok) == EFW_OK);
    CHECK(efw_app_add_task(&failing_app, &app_fault_task) == EFW_OK);
    CHECK(efw_app_start(&failing_app) == EFW_OK);
    fake_time_ms_value = 10u;
    CHECK(efw_app_step(&failing_app) == EFW_ERR_INVALID);
    CHECK(fake_action_calls == 0u);
    CHECK(app_step_observer_calls == 0u);
    app_task_result = EFW_ERR_IO;
    fake_time_ms_value = 20u;
    CHECK(efw_app_step(&failing_app) == EFW_ERR_IO);
    CHECK(fake_action_calls == 1u);
    CHECK(fake_last_action == EFW_PLATFORM_FAULT_SAFE_STATE);
    CHECK(app_step_observer_calls == 1u);
    CHECK(app_last_fault_status == EFW_ERR_IO);
    CHECK(action_sequence < observer_sequence);
    CHECK(efw_app_stop(&failing_app) == EFW_OK);

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_app_set_fault_policy(0) == EFW_ERR_FROZEN);
    return 0;
}
