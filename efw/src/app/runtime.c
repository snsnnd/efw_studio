/**
 * @file    runtime.c
 * @brief   Generic application runtime implementation
 */

#include "efw/app/runtime.h"

#include "efw/efw.h"

#include "efw/core/execution_guard.h"
#include "../internal/app_runtime.h"
#include "../internal/module_registry.h"
#include "../internal/registry.h"
#include "../internal/scheduler.h"

#include <stdatomic.h>

static efw_app_trace_fn_t g_app_trace_callback;
static void *g_app_trace_user;
static efw_app_fault_fn_t g_app_fault_callback;
static void *g_app_fault_user;
static efw_platform_fault_policy_t g_app_fault_policy;
static efw_app_time_ms_fn_t g_app_time_callback;
static void *g_app_time_user;
static bool app_in_task_context(void)
{
    return efw_platform_require_task_context() == EFW_OK;
}

/* 以下执行互斥状态只在 app 泵（module + scheduler）内使用；
 * 两者任一关闭时这些符号将无人引用，必须一并裁掉。 */
#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER

static uint8_t g_app_execution_owner;
static efw_execution_guard_t g_app_execution_guard = {
    ATOMIC_FLAG_INIT,
    &g_app_execution_owner,
    1u
};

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

#endif /* EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER */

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

#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER

/* Parameter, ordering and capacity errors are caller bugs: report them via
 * diagnostics/return value, but never escalate them to WATCHDOG/RESET.  Only
 * genuine runtime failures (I/O, deadline) reach the fault policy. */
static bool app_status_is_usage_error(efw_status_t status)
{
    switch (status) {
    case EFW_ERR_INVALID:
    case EFW_ERR_FULL:
    case EFW_ERR_NOT_FOUND:
    case EFW_ERR_ALREADY_EXISTS:
    case EFW_ERR_NOT_READY:
    case EFW_ERR_RANGE:
    case EFW_ERR_UNSUPPORTED:
    case EFW_ERR_INVALID_STATE:
    case EFW_ERR_FROZEN:
    case EFW_ERR_INVALID_HANDLE:
    case EFW_ERR_BUSY:
        return true;
    default:
        return false;
    }
}

static void app_report_fault(const char *phase, efw_status_t status)
{
    efw_status_t action_status;

    if (status == EFW_OK || app_status_is_usage_error(status) ||
        !app_in_task_context()) return;
    action_status = efw_platform_apply_fault_policy(&g_app_fault_policy);
    if (action_status != EFW_OK) {
        efw_diag_set(action_status, "app", phase, "fault action failed");
    }
    if (g_app_fault_callback) {
        g_app_fault_callback(phase, status, g_app_fault_user);
    }
}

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

efw_status_t efw_app_add_task(efw_app_t *app, const efw_task_descriptor_t *task)
{
    efw_status_t s = app_execution_enter(true);
    size_t index;

    if (s != EFW_OK) return s;
    s = app_functional_require_configuring(app);
    if (s == EFW_OK && (!task || !task->name || !task->fn)) s = EFW_ERR_INVALID;
    if (s == EFW_OK && app->task_count >= EFW_MAX_SCHEDULER_TASKS) s = EFW_ERR_FULL;
    for (index = 0u; s == EFW_OK && index < app->task_count; ++index) {
        if (efw_name_eq(app->task_names[index], task->name)) s = EFW_ERR_ALREADY_EXISTS;
    }
    if (s == EFW_OK) {
        s = efw_scheduler_register_descriptor(task);
        if (s == EFW_OK) {
            app->task_names[app->task_count++] = task->name;
        }
    }
    return app_functional_leave("app.add_task", task ? task->name : "app", s);
}

efw_status_t efw_app_remove_task(efw_app_t *app, const char *name)
{
    efw_status_t s = app_execution_enter(true);
    size_t index;
    size_t found = SIZE_MAX;

    if (s != EFW_OK) return s;
    s = app_functional_require_current(app);
    if (s == EFW_OK && !name) s = EFW_ERR_INVALID;
    if (s == EFW_OK) {
        efw_lifecycle_state_t state = efw_lifecycle_get_state();
        if (state == EFW_LIFECYCLE_RESET || state == EFW_LIFECYCLE_FROZEN ||
            state == EFW_LIFECYCLE_RUNNING) {
            s = state == EFW_LIFECYCLE_RESET ? EFW_ERR_NOT_READY : EFW_ERR_INVALID_STATE;
        }
    }
    for (index = 0u; s == EFW_OK && index < app->task_count; ++index) {
        if (efw_name_eq(app->task_names[index], name)) {
            found = index;
        }
    }
    if (s == EFW_OK && found == SIZE_MAX) s = EFW_ERR_NOT_FOUND;
    if (s == EFW_OK) {
        s = efw_scheduler_unregister(name);
        if (s == EFW_OK) {
            for (index = found; index + 1u < app->task_count; ++index) {
                app->task_names[index] = app->task_names[index + 1u];
            }
            app->task_names[--app->task_count] = 0;
        }
    }
    return app_functional_leave("app.remove_task", name ? name : "app", s);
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

/* Walk the one-way lifecycle to its terminal state.  CONFIGURING/FROZEN have
 * no direct edge to SAFE_STOP, so the abort path passes through the adjacent
 * transitional states without invoking any module callback; module_stop_all()
 * has already quiesced the modules.  This keeps the documented invariant
 * "successful stop => SAFE_STOP" true for every entry state. */
static efw_status_t app_quiesce_to_safe_stop(void)
{
    efw_status_t s;

    switch (efw_lifecycle_get_state()) {
    case EFW_LIFECYCLE_CONFIGURING:
        s = efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN);
        if (s != EFW_OK) return s;
        /* fall through */
    case EFW_LIFECYCLE_FROZEN:
        s = efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING);
        if (s != EFW_OK) return s;
        /* fall through */
    case EFW_LIFECYCLE_RUNNING:
        s = efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE);
        if (s != EFW_OK) return s;
        /* fall through */
    case EFW_LIFECYCLE_MAINTENANCE:
        return efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP);
    case EFW_LIFECYCLE_SAFE_STOP:
        /* A previous transition may have entered SAFE_STOP but failed its
         * idempotent backend action. Retry it before releasing ownership. */
        s = efw_platform_fault_action(EFW_PLATFORM_FAULT_SAFE_STATE);
        return s == EFW_ERR_UNSUPPORTED ? EFW_OK : s;
    case EFW_LIFECYCLE_RESET:
    default:
        return EFW_OK;
    }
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
        while (app->task_count > 0u) {
            const char *name = app->task_names[app->task_count - 1u];
            s = efw_scheduler_unregister(name);
            if (s != EFW_OK) break;
            app->task_names[--app->task_count] = 0;
        }
    }
    if (s == EFW_OK) {
        s = app_quiesce_to_safe_stop();
    }
    if (s == EFW_OK) {
        app->state = EFW_APP_STATE_STOPPED;
        g_functional_app = 0;
        g_functional_app_epoch = 0u;
        app->task_count = 0u;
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
