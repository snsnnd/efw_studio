/**
 * @file    runtime.c
 * @brief   Generic application runtime implementation
 */

#include "efw/app/runtime.h"

#include "efw/efw.h"

#include "efw/core/execution_guard.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/scheduler.h"

#include <stdatomic.h>

static efw_app_trace_fn_t g_app_trace_callback;
static void *g_app_trace_user;
static efw_app_fault_fn_t g_app_fault_callback;
static void *g_app_fault_user;
static efw_platform_fault_policy_t g_app_fault_policy;
static efw_app_time_ms_fn_t g_app_time_callback;
static void *g_app_time_user;
static uint8_t g_app_execution_owner;
static efw_execution_guard_t g_app_execution_guard = {
    ATOMIC_FLAG_INIT,
    &g_app_execution_owner,
    1u
};

static bool app_in_task_context(void)
{
    return efw_platform_require_task_context() == EFW_OK;
}

static efw_status_t app_execution_enter(bool require_runtime)
{
    efw_lifecycle_state_t lifecycle_state = efw_lifecycle_get_state();

    if (require_runtime && lifecycle_state == EFW_LIFECYCLE_RESET) {
        return EFW_ERR_NOT_READY;
    }
    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    return efw_execution_guard_try_acquire(&g_app_execution_guard,
                                           &g_app_execution_owner);
}

static efw_status_t app_execution_leave(efw_status_t operation_status)
{
    efw_status_t release_status = efw_execution_guard_release(
        &g_app_execution_guard, &g_app_execution_owner);
    return release_status == EFW_OK ? operation_status : release_status;
}

typedef void (*efw_app_generated_step_fn_t)(void);

#if EFW_ENABLE_SCHEDULER
typedef struct {
    const efw_app_generated_runtime_t *runtime;
    efw_scheduler_handle_t handle;
} efw_generated_scheduler_binding_t;

static efw_generated_scheduler_binding_t
    g_generated_scheduler_bindings[EFW_MAX_SCHEDULER_TASKS];

static void generated_reconcile_scheduler_bindings(void)
{
    for (size_t i = 0u; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        efw_generated_scheduler_binding_t *binding =
            &g_generated_scheduler_bindings[i];
        const efw_scheduler_slot_t *slot;

        if (!binding->runtime || binding->handle == 0u) continue;
        if (efw_scheduler_get_by_handle(binding->handle, &slot) != EFW_OK) {
            *binding = (efw_generated_scheduler_binding_t){ 0 };
        }
    }
}

static size_t generated_scheduler_binding_count(void)
{
    size_t count = 0u;

    for (size_t i = 0u; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        if (g_generated_scheduler_bindings[i].runtime &&
            g_generated_scheduler_bindings[i].handle != 0u) {
            ++count;
        }
    }
    return count;
}

static size_t generated_scheduler_binding_free_index(void)
{
    for (size_t i = 0u; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        if (!g_generated_scheduler_bindings[i].runtime ||
            g_generated_scheduler_bindings[i].handle == 0u) {
            return i;
        }
    }
    return EFW_MAX_SCHEDULER_TASKS;
}

static bool generated_scheduler_runtime_is_bound(
    const efw_app_generated_runtime_t *runtime)
{
    for (size_t i = 0u; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        if (g_generated_scheduler_bindings[i].runtime == runtime &&
            g_generated_scheduler_bindings[i].handle != 0u) {
            return true;
        }
    }
    return false;
}
#endif

void efw_app_set_trace_callback(efw_app_trace_fn_t callback, void *user) {
    if (!app_in_task_context()) return;
    g_app_trace_callback = callback;
    g_app_trace_user = user;
}

void efw_app_set_fault_callback(efw_app_fault_fn_t callback, void *user) {
    if (!app_in_task_context()) return;
    g_app_fault_callback = callback;
    g_app_fault_user = user;
}

efw_status_t efw_app_set_fault_policy(const efw_platform_fault_policy_t *policy) {
    efw_lifecycle_state_t lifecycle_state = efw_lifecycle_get_state();

    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    if (lifecycle_state != EFW_LIFECYCLE_RESET &&
        lifecycle_state != EFW_LIFECYCLE_CONFIGURING) {
        return EFW_ERR_FROZEN;
    }
    if (policy && policy->enabled > 1u) return EFW_ERR_RANGE;
    if (policy && policy->enabled != 0u &&
        (uint32_t)policy->action > (uint32_t)EFW_PLATFORM_FAULT_REQUEST_RESET) {
        return EFW_ERR_RANGE;
    }
    g_app_fault_policy = policy ? *policy : (efw_platform_fault_policy_t){ 0 };
    return EFW_OK;
}

static void app_report_fault(const char *phase, efw_status_t status)
{
    efw_status_t action_status;

    if (status == EFW_OK || !app_in_task_context()) return;
    action_status = efw_platform_apply_fault_policy(&g_app_fault_policy);
    if (action_status != EFW_OK) {
        efw_diag_set(action_status, "app", phase, "fault action failed");
    }
    if (g_app_fault_callback) {
        g_app_fault_callback(phase, status, g_app_fault_user);
    }
}

#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER
static efw_app_t *g_functional_app;
/* Keep the owner epoch separately: never dereference an obsolete owner after reset. */
static uint32_t g_functional_app_epoch;

static efw_status_t app_functional_require_current(const efw_app_t *app)
{
    if (!app) return EFW_ERR_INVALID;
    if (!app->epoch || app->epoch != efw_lifecycle_get_epoch()) return EFW_ERR_NOT_READY;
    if (g_functional_app != app || g_functional_app_epoch != app->epoch) {
        return app->state == EFW_APP_STATE_STOPPED ? EFW_ERR_INVALID_STATE : EFW_ERR_NOT_READY;
    }
    return EFW_OK;
}

static efw_status_t app_functional_require_configuring(const efw_app_t *app)
{
    efw_status_t s = app_functional_require_current(app);
    if (s != EFW_OK) return s;
    if (app->state != EFW_APP_STATE_CONFIGURING) return EFW_ERR_FROZEN;
    return efw_lifecycle_require_configuring();
}

static size_t app_functional_handle_index(const efw_app_t *app,
                                          efw_module_handle_t handle)
{
    for (size_t i = 0; i < app->module_count; ++i) {
        if (app->handles[i] == handle) return i;
    }
    return app->module_count;
}

static efw_status_t app_functional_leave(const char *phase, const char *object,
                                         efw_status_t status)
{
    if (status != EFW_OK && object) efw_diag_set(status, "app", object, phase);
    app_report_fault(phase, status);
    return app_execution_leave(status);
}

static uint32_t app_platform_time_ms(void *user)
{
    EFW_UNUSED(user);
    return efw_platform_time_ms();
}

static uint32_t app_platform_time_us(void *user)
{
    EFW_UNUSED(user);
    return efw_platform_time_us();
}

efw_status_t efw_app_prepare(efw_app_t *app, efw_app_step_fn_t platform_init)
{
    efw_status_t s = app_execution_enter(false);
    if (s != EFW_OK) return s;
    if (!app || !platform_init) return app_functional_leave("app.prepare", "app", EFW_ERR_INVALID);
    if (g_functional_app && g_functional_app_epoch == efw_lifecycle_get_epoch()) {
        return app_functional_leave("app.prepare", "app", EFW_ERR_BUSY);
    }
    /* Explicit legacy resets invalidate the owner; do not erase a running legacy app. */
    if (efw_lifecycle_get_state() == EFW_LIFECYCLE_RUNNING ||
        efw_lifecycle_get_state() == EFW_LIFECYCLE_MAINTENANCE) {
        return app_functional_leave("app.prepare", "app", EFW_ERR_BUSY);
    }
    s = efw_init();
    if (s != EFW_OK) return app_functional_leave("app.prepare", "app", s);
    *app = (efw_app_t){ 0 };
    app->epoch = efw_lifecycle_get_epoch();
    app->state = EFW_APP_STATE_FAILED;
    g_functional_app = 0;
    g_functional_app_epoch = 0u;
    s = platform_init();
    if (s == EFW_OK && !efw_platform_is_initialized()) s = EFW_ERR_NOT_READY;
    if (s == EFW_OK && (efw_module_count() != 0u || efw_scheduler_task_count() != 0u)) {
        s = EFW_ERR_INVALID_STATE;
    }
    if (s == EFW_OK) {
        s = efw_scheduler_set_time_providers(app_platform_time_ms, app_platform_time_us, 0);
    }
    if (s == EFW_OK) {
        app->state = EFW_APP_STATE_CONFIGURING;
        g_functional_app = app;
        g_functional_app_epoch = app->epoch;
    }
    return app_functional_leave("app.prepare", "app", s);
}

efw_status_t efw_app_add_module(efw_app_t *app, const efw_module_ops_t *module,
                               efw_module_handle_t *out_handle)
{
    efw_status_t s;
    efw_module_handle_t module_handle = 0u;
    bool registered = false;

    if (out_handle) *out_handle = 0u;
    s = app_execution_enter(true);
    if (s != EFW_OK) return s;
    s = app_functional_require_configuring(app);
    if (s == EFW_OK && (!module || !out_handle)) s = EFW_ERR_INVALID;
    if (s == EFW_OK && module->config.period_ms > (uint32_t)INT32_MAX) s = EFW_ERR_RANGE;
    if (s == EFW_OK && app->module_count >= EFW_MAX_MODULES) s = EFW_ERR_FULL;
    if (s == EFW_OK) {
        s = efw_module_register(module);
        if (s == EFW_OK) {
            registered = true;
            s = efw_module_get_handle(module->name, &module_handle);
        }
        if (s == EFW_OK && module->config.period_ms != 0u) {
            efw_scheduler_handle_t task_handle;
            s = efw_module_register_scheduler_task(module->name, &module->config,
                                                   &task_handle);
        }
        if (s != EFW_OK && registered) {
            (void)efw_module_unregister(module->name);
            module_handle = 0u;
        }
        if (s == EFW_OK) {
            app->modules[app->module_count] = module;
            app->handles[app->module_count] = module_handle;
            ++app->module_count;
            *out_handle = module_handle;
        }
    }
    return app_functional_leave("app.add_module", module ? module->name : "app", s);
}

efw_status_t efw_app_add_dependency(efw_app_t *app,
                                   efw_module_handle_t dependent,
                                   efw_module_handle_t dependency)
{
    const efw_module_ops_t *dependent_ops = 0;
    const efw_module_ops_t *dependency_ops = 0;
    efw_status_t s = app_execution_enter(true);
    if (s != EFW_OK) return s;
    s = app_functional_require_configuring(app);
    if (s == EFW_OK &&
        (dependent == 0u || dependency == 0u ||
         app_functional_handle_index(app, dependent) >= app->module_count ||
         app_functional_handle_index(app, dependency) >= app->module_count)) {
        s = EFW_ERR_NOT_FOUND;
    }
    if (s == EFW_OK) s = efw_module_get_by_handle(dependent, &dependent_ops);
    if (s == EFW_OK) s = efw_module_get_by_handle(dependency, &dependency_ops);
    if (s == EFW_OK) {
        s = efw_module_add_dependency(dependent_ops->name, dependency_ops->name);
    }
    return app_functional_leave("app.add_dependency",
                                dependent_ops ? dependent_ops->name : "app", s);
}

efw_status_t efw_app_start(efw_app_t *app)
{
    efw_status_t s = app_execution_enter(true);
    if (s != EFW_OK) return s;
    s = app_functional_require_current(app);
    if (s != EFW_OK) return app_functional_leave("app.start", 0, s);
    if (app->state == EFW_APP_STATE_RUNNING &&
        efw_lifecycle_get_state() == EFW_LIFECYCLE_RUNNING) return app_execution_leave(EFW_OK);
    if (app->state != EFW_APP_STATE_CONFIGURING) {
        return app_functional_leave("app.start", 0, EFW_ERR_INVALID_STATE);
    }
    s = efw_lifecycle_require_configuring();
    if (s == EFW_OK) s = efw_module_init_all();
    if (s == EFW_OK) s = efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN);
    if (s == EFW_OK) s = efw_module_start_all();
    if (s == EFW_OK) s = efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING);
    if (s == EFW_OK) {
        app->state = EFW_APP_STATE_RUNNING;
    } else {
        efw_status_t cleanup = efw_module_stop_all();
        app->state = EFW_APP_STATE_FAILED;
        if (cleanup != EFW_OK) app_report_fault("app.start.cleanup", cleanup);
    }
    return app_functional_leave("app.start", 0, s);
}

efw_status_t efw_app_step(efw_app_t *app)
{
    efw_status_t s = app_execution_enter(true);
    if (s != EFW_OK) return s;
    s = app_functional_require_current(app);
    if (s == EFW_OK && (app->state != EFW_APP_STATE_RUNNING ||
                        efw_lifecycle_get_state() != EFW_LIFECYCLE_RUNNING)) {
        s = EFW_ERR_INVALID_STATE;
    }
    if (s == EFW_OK) s = efw_scheduler_tick(0u);
    return app_functional_leave("app.step", 0, s);
}

efw_status_t efw_app_stop(efw_app_t *app)
{
    efw_status_t s = app_execution_enter(true);
    if (s != EFW_OK) return s;
    if (app && app->epoch == efw_lifecycle_get_epoch() &&
        app->state == EFW_APP_STATE_STOPPED) return app_execution_leave(EFW_OK);
    s = app_functional_require_current(app);
    if (s != EFW_OK) return app_functional_leave("app.stop", 0, s);
    if (efw_lifecycle_get_state() == EFW_LIFECYCLE_RUNNING) {
        s = efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE);
        if (s != EFW_OK) return app_functional_leave("app.stop", 0, s);
    }
    app->state = EFW_APP_STATE_STOPPING;
    s = efw_module_stop_all();
    if (s == EFW_OK) {
        if (efw_lifecycle_get_state() == EFW_LIFECYCLE_MAINTENANCE) {
            s = efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP);
        } else if (efw_lifecycle_get_state() == EFW_LIFECYCLE_SAFE_STOP) {
            /* A previous transition may have entered SAFE_STOP but failed its
             * idempotent backend action. Retry it before releasing ownership. */
            s = efw_platform_fault_action(EFW_PLATFORM_FAULT_SAFE_STATE);
            if (s == EFW_ERR_UNSUPPORTED) s = EFW_OK;
        }
    }
    if (s == EFW_OK) {
        app->state = EFW_APP_STATE_STOPPED;
        g_functional_app = 0;
        g_functional_app_epoch = 0u;
    }
    return app_functional_leave("app.stop", 0, s);
}
#endif

void efw_app_set_time_provider(efw_app_time_ms_fn_t callback, void *user) {
    if (!app_in_task_context()) return;
    g_app_time_callback = callback;
    g_app_time_user = user;
}

uint32_t efw_app_current_time_ms(void) {
    if (!app_in_task_context()) return 0u;
    return g_app_time_callback ? g_app_time_callback(g_app_time_user) : 0u;
}

void efw_app_trace_event(const char *event, const char *name, efw_status_t status) {
    if (!app_in_task_context()) return;
    efw_app_trace_event_ex(event, name, status, efw_app_current_time_ms(), EFW_APP_TRACE_DURATION_UNKNOWN);
}

void efw_app_trace_event_ex(const char *event, const char *name, efw_status_t status, uint32_t mcu_time_ms, uint32_t duration_ms) {
    if (!app_in_task_context()) return;
    if (g_app_trace_callback) {
        g_app_trace_callback(event, name, status, mcu_time_ms, duration_ms, g_app_trace_user);
    }
}

static efw_status_t run_optional_step(const char *name, efw_app_step_fn_t step) {
    efw_status_t status;
    uint32_t start_ms;
    uint32_t end_ms;
    if (!step) return EFW_OK;
    start_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.step.begin", name, EFW_OK, start_ms, EFW_APP_TRACE_DURATION_UNKNOWN);
    status = step();
    end_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.step.end", name, status, end_ms, end_ms - start_ms);
    app_report_fault(name, status);
    return status;
}

static efw_status_t run_generated_step(const char *name, efw_app_generated_step_fn_t step) {
    uint32_t start_ms;
    uint32_t end_ms;

    if (!step) return EFW_OK;
    start_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.step.begin", name, EFW_OK, start_ms, EFW_APP_TRACE_DURATION_UNKNOWN);
    step();
    end_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.step.end", name, EFW_OK, end_ms, end_ms - start_ms);
    return EFW_OK;
}

efw_status_t efw_app_init(const efw_app_manifest_t *manifest) {
    efw_status_t s;
    uint32_t start_ms;
    uint32_t end_ms;

    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    if (!manifest) {
        app_report_fault("app.init", EFW_ERR_INVALID);
        return EFW_ERR_INVALID;
    }

    s = app_execution_enter(false);
    if (s != EFW_OK) return s;
    s = efw_init();
    if (s != EFW_OK) return app_execution_leave(s);

    start_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.init.begin", "app", EFW_OK, start_ms, EFW_APP_TRACE_DURATION_UNKNOWN);

    s = run_optional_step("init_pools", manifest->init_pools);
    if (s != EFW_OK) goto init_end;

    s = run_optional_step("register_platform", manifest->register_platform);
    if (s != EFW_OK) goto init_end;

    s = run_optional_step("register_components", manifest->register_components);
    if (s != EFW_OK) goto init_end;

    s = run_optional_step("bind_handles", manifest->bind_handles);

init_end:
    end_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.init.end", "app", s, end_ms, end_ms - start_ms);
    return app_execution_leave(s);
}

efw_status_t efw_app_update_1ms(const efw_app_manifest_t *manifest) {
    efw_status_t status;
    efw_status_t enter_status;
    uint32_t start_ms;
    uint32_t end_ms;
    if (!manifest || !manifest->update_1ms) {
        app_report_fault("update_1ms", EFW_ERR_INVALID);
        return EFW_ERR_INVALID;
    }
    enter_status = app_execution_enter(true);
    if (enter_status != EFW_OK) return enter_status;
    start_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.update.begin", "update_1ms", EFW_OK, start_ms, EFW_APP_TRACE_DURATION_UNKNOWN);
    status = manifest->update_1ms();
    end_ms = efw_app_current_time_ms();
    efw_app_trace_event_ex("app.update.end", "update_1ms", status, end_ms, end_ms - start_ms);
    app_report_fault("update_1ms", status);
    return app_execution_leave(status);
}

efw_status_t efw_app_generated_init(const efw_app_generated_runtime_t *runtime) {
    efw_status_t status;

    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    if (!runtime) {
        app_report_fault("generated.init", EFW_ERR_INVALID);
        return EFW_ERR_INVALID;
    }
    status = app_execution_enter(true);
    if (status != EFW_OK) return status;
    status = run_generated_step("generated.init", runtime->init);
    return app_execution_leave(status);
}

static efw_status_t app_generated_tick_impl(const efw_app_generated_runtime_t *runtime,
                                            bool scheduler_owner)
{
    efw_status_t enter_status;
    efw_status_t status;

    if (!runtime || !runtime->tick) {
        app_report_fault("generated.tick", EFW_ERR_INVALID);
        return EFW_ERR_INVALID;
    }
    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;

#if EFW_ENABLE_SCHEDULER
    if (!scheduler_owner) {
        generated_reconcile_scheduler_bindings();
        if (generated_scheduler_runtime_is_bound(runtime)) return EFW_ERR_BUSY;
    }
#else
    EFW_UNUSED(scheduler_owner);
#endif

    enter_status = app_execution_enter(true);
    if (enter_status != EFW_OK) return enter_status;
    status = run_generated_step("generated.tick", runtime->tick);
    return app_execution_leave(status);
}

efw_status_t efw_app_generated_tick(const efw_app_generated_runtime_t *runtime) {
    return app_generated_tick_impl(runtime, false);
}

#if EFW_ENABLE_SCHEDULER
static efw_status_t generated_scheduler_tick(void *ctx) {
    efw_status_t status;
    status = app_generated_tick_impl(
        (const efw_app_generated_runtime_t *)ctx, true);
    return status;
}

efw_status_t efw_app_generated_register_scheduler_task(const efw_app_generated_runtime_t *runtime,
                                                       const char *name,
                                                       uint32_t period_ms,
                                                       efw_scheduler_handle_t *out_handle) {
    efw_scheduler_task_descriptor_t task;
    efw_status_t status;
    efw_status_t lifecycle_status;
    size_t binding_index = EFW_MAX_SCHEDULER_TASKS;

    if (!runtime || !runtime->tick || !name || !out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;

    /* Reconcile external efw_scheduler_unregister() calls and old lifecycle
     * epochs before reserving one of the fixed binding slots. */
    for (size_t i = 0u; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        efw_generated_scheduler_binding_t *binding =
            &g_generated_scheduler_bindings[i];
        const efw_scheduler_slot_t *slot;

        if (!binding->runtime || binding->handle == 0u) {
            if (binding_index == EFW_MAX_SCHEDULER_TASKS) binding_index = i;
            continue;
        }
        if (efw_scheduler_get_by_handle(binding->handle, &slot) != EFW_OK) {
            *binding = (efw_generated_scheduler_binding_t){ 0 };
            if (binding_index == EFW_MAX_SCHEDULER_TASKS) binding_index = i;
        } else if (binding->runtime == runtime) {
            /* One generated runtime has one Scheduler-owned pump.  The name
             * is only the Scheduler diagnostic identity; accepting a second
             * name here would create a hidden second execution loop. */
            return EFW_ERR_ALREADY_EXISTS;
        }
    }
    if (binding_index >= EFW_MAX_SCHEDULER_TASKS) return EFW_ERR_FULL;

    task.name = name;
    task.fn = generated_scheduler_tick;
    task.ctx = (void *)runtime;
    task.config.period_ms = period_ms;
    task.config.deadline_ms = 0u;
    task.config.budget_us = 0u;
    task.config.criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT;
    task.config.overrun_policy = EFW_MODULE_OVERRUN_RECORD;
    task.config.callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK;

    status = efw_scheduler_register_descriptor(&task);
    if (status != EFW_OK) return status;
    status = efw_scheduler_get_handle(name, out_handle);
    if (status != EFW_OK) {
        (void)efw_scheduler_unregister(name);
        *out_handle = 0u;
        return status;
    }
    g_generated_scheduler_bindings[binding_index].runtime = runtime;
    g_generated_scheduler_bindings[binding_index].handle = *out_handle;
    return status;
}

efw_status_t efw_app_generated_register_scheduler_tasks(
    const efw_app_generated_runtime_t *runtime,
    const efw_app_generated_manifest_t *manifest)
{
    efw_status_t status;
    size_t registered = 0u;
    uint32_t existing_scheduler_tasks;

    if (!runtime || !manifest || !manifest->scheduler_tasks ||
        manifest->scheduler_task_count == 0u) {
        return EFW_ERR_INVALID;
    }
    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    status = efw_lifecycle_require_configuring();
    if (status != EFW_OK) return status;

    generated_reconcile_scheduler_bindings();
    if (generated_scheduler_runtime_is_bound(runtime)) {
        return EFW_ERR_ALREADY_EXISTS;
    }
    if (generated_scheduler_binding_count() + manifest->scheduler_task_count >
        EFW_MAX_SCHEDULER_TASKS) {
        return EFW_ERR_FULL;
    }
    existing_scheduler_tasks = efw_scheduler_task_count();
    if (existing_scheduler_tasks + manifest->scheduler_task_count >
        EFW_MAX_SCHEDULER_TASKS) {
        return EFW_ERR_FULL;
    }

    for (uint16_t i = 0u; i < manifest->scheduler_task_count; ++i) {
        const efw_scheduler_task_descriptor_t *task =
            &manifest->scheduler_tasks[i];
        efw_scheduler_handle_t handle;
        size_t binding_index;

        status = efw_scheduler_register_descriptor(task);
        if (status != EFW_OK) goto rollback;
        ++registered;
        status = efw_scheduler_get_handle(task->name, &handle);
        if (status != EFW_OK) goto rollback;
        binding_index = generated_scheduler_binding_free_index();
        if (binding_index >= EFW_MAX_SCHEDULER_TASKS) {
            status = EFW_ERR_FULL;
            goto rollback;
        }
        g_generated_scheduler_bindings[binding_index].runtime = runtime;
        g_generated_scheduler_bindings[binding_index].handle = handle;
    }
    return EFW_OK;

rollback:
    for (size_t i = 0u; i < registered; ++i) {
        (void)efw_scheduler_unregister(manifest->scheduler_tasks[i].name);
    }
    generated_reconcile_scheduler_bindings();
    return status;
}

efw_status_t efw_app_generated_unregister_scheduler_tasks(
    const efw_app_generated_runtime_t *runtime)
{
    efw_status_t status;
    bool found = false;

    if (!runtime) return EFW_ERR_INVALID;
    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    status = efw_lifecycle_require_configuring();
    if (status != EFW_OK) return status;
    generated_reconcile_scheduler_bindings();

    for (size_t i = 0u; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        efw_generated_scheduler_binding_t *binding =
            &g_generated_scheduler_bindings[i];
        const efw_scheduler_slot_t *slot;

        if (binding->runtime != runtime || binding->handle == 0u) continue;
        found = true;
        if (efw_scheduler_get_by_handle(binding->handle, &slot) == EFW_OK) {
            status = efw_scheduler_unregister(slot->def.name);
            if (status != EFW_OK) return status;
        }
        *binding = (efw_generated_scheduler_binding_t){ 0 };
    }
    return found ? EFW_OK : EFW_ERR_NOT_FOUND;
}
#endif

#if EFW_ENABLE_EVENT
efw_status_t efw_app_generated_topic_publish(
    const efw_app_generated_manifest_t *manifest,
    uint16_t topic_index,
    const void *data,
    uint16_t size)
{
    const efw_app_generated_topic_descriptor_t *topic;

    if (!manifest || !manifest->topics || topic_index >= manifest->topic_count) {
        return EFW_ERR_INVALID;
    }
    if (!app_in_task_context()) return EFW_ERR_INVALID_STATE;
    topic = &manifest->topics[topic_index];
    if (size != topic->payload_size) return EFW_ERR_RANGE;
    return efw_topic_publish(topic->topic_id, data, size);
}
#endif
