#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/execution_guard.h"
#include "efw/core/lifecycle.h"
#include "internal/registry.h"
#include "efw/platform/platform.h"
#include "efw/state/state_machine.h"
#include <stdatomic.h>

#if EFW_ENABLE_STATE_MACHINE

static efw_sm_context_t *g_sm_pool[EFW_MAX_STATE_MACHINES];
static size_t g_sm_n;
static efw_sm_trace_fn_t g_sm_trace_callback;
static void *g_sm_trace_user;
static efw_handle_slot_t g_sm_handle_slots[EFW_MAX_STATE_MACHINES];
static efw_handle_registry_t g_sm_handles;
static efw_execution_guard_t g_sm_execution_guards[EFW_MAX_STATE_MACHINES];
static efw_sm_context_t *g_sm_guard_contexts[EFW_MAX_STATE_MACHINES];
static _Atomic(uint8_t) g_sm_enumerating;

static efw_execution_guard_t *sm_guard_for(const efw_sm_context_t *ctx)
{
    if (!ctx) return 0;
    for (size_t i = 0u; i < EFW_MAX_STATE_MACHINES; ++i) {
        if (g_sm_guard_contexts[i] == ctx) return &g_sm_execution_guards[i];
    }
    return 0;
}

static efw_status_t sm_guard_reserve(efw_sm_context_t *ctx,
                                     efw_execution_guard_t **out_guard)
{
    efw_execution_guard_t *guard;

    if (!ctx || !out_guard) return EFW_ERR_INVALID;
    guard = sm_guard_for(ctx);
    if (guard) {
        *out_guard = guard;
        return EFW_OK;
    }
    for (size_t i = 0u; i < EFW_MAX_STATE_MACHINES; ++i) {
        if (g_sm_guard_contexts[i]) continue;
        if (efw_execution_guard_init(&g_sm_execution_guards[i], ctx) != EFW_OK) {
            return EFW_ERR_INVALID;
        }
        g_sm_guard_contexts[i] = ctx;
        *out_guard = &g_sm_execution_guards[i];
        return EFW_OK;
    }
    return EFW_ERR_FULL;
}

static void sm_guard_release_reservation(const efw_sm_context_t *ctx)
{
    if (!ctx) return;
    for (size_t i = 0u; i < EFW_MAX_STATE_MACHINES; ++i) {
        if (g_sm_guard_contexts[i] == ctx) {
            g_sm_guard_contexts[i] = 0;
            return;
        }
    }
}

static efw_status_t sm_guard_check_quiescent(const efw_sm_context_t *ctx)
{
    efw_execution_guard_t *guard = sm_guard_for(ctx);
    efw_status_t s;

    if (!guard) return EFW_OK;
    s = efw_execution_guard_try_acquire(guard, ctx);
    if (s != EFW_OK) return s;
    return efw_execution_guard_release(guard, ctx);
}

static efw_status_t sm_guard_enter(efw_sm_context_t *ctx,
                                   efw_execution_guard_t **out_guard)
{
    efw_status_t s = sm_guard_reserve(ctx, out_guard);
    if (s != EFW_OK) return s;
    return efw_execution_guard_try_acquire(*out_guard, ctx);
}

static efw_status_t sm_guard_leave(efw_execution_guard_t *guard,
                                   const efw_sm_context_t *ctx,
                                   efw_status_t operation_status)
{
    efw_status_t release_status = efw_execution_guard_release(guard, ctx);
    return release_status == EFW_OK ? operation_status : release_status;
}

static efw_status_t sm_require_runtime(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_SAFE_STOP ? EFW_ERR_INVALID_STATE : EFW_OK;
}

static bool sm_state_valid(const efw_state_def_t *state)
{
    return state && efw_name_valid(state->name);
}

static efw_status_t sm_validate_transitions(const efw_sm_transition_t *transitions,
                                            uint8_t count)
{
    if (count > 0u && !transitions) return EFW_ERR_INVALID;
    for (uint8_t i = 0u; i < count; ++i) {
        if (!sm_state_valid(transitions[i].to) ||
            (transitions[i].from && !sm_state_valid(transitions[i].from))) {
            return EFW_ERR_INVALID;
        }
    }
    return EFW_OK;
}

/* 状态机上下文本身由应用拥有，注册表只保存指针并提供按名索引。 */
void efw_sm_set_trace_callback(efw_sm_trace_fn_t callback, void *user) {
    if (efw_platform_require_task_context() != EFW_OK) return;
    g_sm_trace_callback = callback;
    g_sm_trace_user = user;
}

static efw_status_t sm_enter(efw_sm_context_t *ctx) {
    if (!ctx || !ctx->current) return EFW_OK;
    if (ctx->current->on_enter) {
        efw_status_t s = ctx->current->on_enter(ctx->current->ctx);
        if (s != EFW_OK) return s;
    }
    ctx->entered_ms = ctx->elapsed_ms;
    return EFW_OK;
}

static efw_status_t sm_exit(efw_sm_context_t *ctx) {
    if (!ctx || !ctx->current) return EFW_OK;
    if (ctx->current->on_exit) {
        return ctx->current->on_exit(ctx->current->ctx);
    }
    return EFW_OK;
}

static efw_status_t sm_registry_require_resettable(void)
{
    if (efw_handle_registry_is_current(&g_sm_handles) && g_sm_n != 0u) {
        return EFW_ERR_BUSY;
    }
    return EFW_OK;
}

static efw_status_t sm_registry_require_current(void)
{
    return efw_handle_registry_is_current(&g_sm_handles)
        ? EFW_OK : EFW_ERR_NOT_READY;
}

static int sm_eval_transition(const efw_sm_transition_t *t, const efw_sm_context_t *ctx, uint32_t time_in_state) {
    /* timeout 和 condition 是 OR 关系；from=NULL 表示全局转移。 */
    if (t->from && t->from != ctx->current) return 0;
    if (t->timeout_ms > 0 && time_in_state >= t->timeout_ms) return 1;
    if (t->condition && t->condition()) return 1;
    return 0;
}

efw_status_t efw_sm_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (atomic_load_explicit(&g_sm_enumerating, memory_order_acquire) != 0u) {
        return EFW_ERR_BUSY;
    }
    s = sm_registry_require_resettable();
    if (s != EFW_OK) return s;
    g_sm_n = 0;
    g_sm_trace_callback = 0;
    g_sm_trace_user = 0;
    for (size_t i = 0; i < EFW_MAX_STATE_MACHINES; ++i) {
        g_sm_pool[i] = 0;
        g_sm_guard_contexts[i] = 0;
    }
    atomic_store_explicit(&g_sm_enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&g_sm_handles, g_sm_handle_slots,
                                    EFW_MAX_STATE_MACHINES, EFW_HANDLE_TAG_STATE_MACHINE);
}

efw_status_t efw_sm_register(efw_sm_context_t *ctx) {
    efw_status_t transition_status;
    efw_execution_guard_t *guard;
    bool guard_was_reserved;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (atomic_load_explicit(&g_sm_enumerating, memory_order_acquire) != 0u) {
        return EFW_ERR_BUSY;
    }
    transition_status = sm_registry_require_current();
    if (transition_status != EFW_OK) return transition_status;
    if (!ctx || !efw_name_valid(ctx->name) || !sm_state_valid(ctx->current)) {
        efw_diag_set(EFW_ERR_INVALID, "sm", 0, "invalid context");
        return EFW_ERR_INVALID;
    }
    transition_status = sm_validate_transitions(ctx->transitions,
                                                ctx->transition_count);
    if (transition_status != EFW_OK) return transition_status;
    for (size_t i = 0; i < g_sm_n; ++i) {
        if (g_sm_pool[i] == ctx) {
            return EFW_ERR_ALREADY_EXISTS;
        }
        if (g_sm_pool[i] && efw_name_eq(g_sm_pool[i]->name, ctx->name)) {
            efw_diag_set(EFW_ERR_ALREADY_EXISTS, "sm", ctx->name, "duplicate name");
            return EFW_ERR_ALREADY_EXISTS;
        }
    }
    if (g_sm_n >= EFW_MAX_STATE_MACHINES) {
        efw_diag_set(EFW_ERR_FULL, "sm", ctx->name, "pool full");
        return EFW_ERR_FULL;
    }
    guard_was_reserved = sm_guard_for(ctx) != 0;
    transition_status = sm_guard_reserve(ctx, &guard);
    if (transition_status != EFW_OK) return transition_status;
    transition_status = sm_guard_check_quiescent(ctx);
    if (transition_status != EFW_OK) {
        if (!guard_was_reserved) sm_guard_release_reservation(ctx);
        return transition_status;
    }
    efw_status_t handle_status = efw_handle_registry_attach(&g_sm_handles, ctx);
    if (handle_status != EFW_OK) {
        sm_guard_release_reservation(ctx);
        return handle_status;
    }
    g_sm_pool[g_sm_n++] = ctx;
    return EFW_OK;
}

efw_status_t efw_sm_get(const char *name, efw_sm_context_t **out_ctx) {
    if (!out_ctx) return EFW_ERR_INVALID;
    *out_ctx = 0;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (sm_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_sm_n; ++i) {
        if (g_sm_pool[i] && efw_name_eq(g_sm_pool[i]->name, name)) {
            *out_ctx = g_sm_pool[i];
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_sm_get_handle(const char *name, efw_sm_handle_t *out_handle) {
    efw_sm_context_t *ctx;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_sm_get(name, &ctx);
    if (s != EFW_OK) return s;
    return efw_handle_registry_get(&g_sm_handles, ctx, out_handle);
}

efw_status_t efw_sm_get_by_handle(efw_sm_handle_t handle, efw_sm_context_t **out_ctx) {
    const void *object;
    efw_status_t s;
    if (!out_ctx) return EFW_ERR_INVALID;
    *out_ctx = 0;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    s = efw_handle_registry_resolve(&g_sm_handles, handle, &object);
    if (s != EFW_OK) return s;
    *out_ctx = (efw_sm_context_t *)object;
    return EFW_OK;
}

efw_status_t efw_sm_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (atomic_load_explicit(&g_sm_enumerating, memory_order_acquire) != 0u) {
        return EFW_ERR_BUSY;
    }
    if (sm_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_sm_n; ++i) {
        if (g_sm_pool[i] && efw_name_eq(g_sm_pool[i]->name, name)) {
            efw_status_t guard_status = sm_guard_check_quiescent(g_sm_pool[i]);
            if (guard_status != EFW_OK) return guard_status;
            if (efw_dependency_has_dependents(EFW_DEPENDENCY_STATE_MACHINE, name)) {
                return EFW_ERR_BUSY;
            }
            (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_STATE_MACHINE, name);
            (void)efw_handle_registry_detach(&g_sm_handles, g_sm_pool[i]);
            for (size_t guard_index = 0u; guard_index < EFW_MAX_STATE_MACHINES;
                 ++guard_index) {
                if (g_sm_guard_contexts[guard_index] == g_sm_pool[i]) {
                    g_sm_guard_contexts[guard_index] = 0;
                    break;
                }
            }
            g_sm_pool[i] = g_sm_pool[--g_sm_n];
            g_sm_pool[g_sm_n] = 0;
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

size_t efw_sm_count(void)
{
    return efw_platform_require_task_context() == EFW_OK &&
           efw_handle_registry_is_current(&g_sm_handles) ? g_sm_n : 0u;
}

void efw_sm_enumerate(efw_sm_enumerate_fn fn, void *user) {
    uint8_t expected = 0u;
    if (!fn || efw_platform_require_task_context() != EFW_OK ||
        sm_registry_require_current() != EFW_OK) return;
    if (!atomic_compare_exchange_strong_explicit(
            &g_sm_enumerating, &expected, 1u,
            memory_order_acq_rel, memory_order_acquire)) return;
    for (size_t i = 0; i < g_sm_n; ++i) {
        if (g_sm_pool[i]) fn(g_sm_pool[i], user);
    }
    atomic_store_explicit(&g_sm_enumerating, 0u, memory_order_release);
}

efw_status_t efw_sm_init(efw_sm_context_t *ctx, const char *name,
                          const efw_state_def_t *initial,
                          const efw_sm_transition_t *transitions, uint8_t count) {
    const char *previous_name = 0;
    const efw_state_def_t *previous_current = 0;
    const efw_sm_transition_t *previous_transitions = 0;
    uint8_t previous_transition_count = 0u;
    uint32_t previous_entered_ms = 0u;
    uint32_t previous_elapsed_ms = 0u;
    bool guard_was_reserved;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!ctx || !efw_name_valid(name) || !sm_state_valid(initial)) return EFW_ERR_INVALID;
    efw_status_t transition_status = sm_validate_transitions(transitions, count);
    if (transition_status != EFW_OK) return transition_status;
    efw_execution_guard_t *guard;
    guard_was_reserved = sm_guard_for(ctx) != 0;
    lifecycle_status = sm_guard_enter(ctx, &guard);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (guard_was_reserved) {
        previous_name = ctx->name;
        previous_current = ctx->current;
        previous_transitions = ctx->transitions;
        previous_transition_count = ctx->transition_count;
        previous_entered_ms = ctx->entered_ms;
        previous_elapsed_ms = ctx->elapsed_ms;
    }
    ctx->name = name;
    ctx->current = initial;
    ctx->transitions = transitions;
    ctx->transition_count = count;
    ctx->elapsed_ms = 0;
    ctx->entered_ms = 0;
    transition_status = sm_enter(ctx);
    if (transition_status != EFW_OK) {
        if (guard_was_reserved) {
            ctx->name = previous_name;
            ctx->current = previous_current;
            ctx->transitions = previous_transitions;
            ctx->transition_count = previous_transition_count;
            ctx->entered_ms = previous_entered_ms;
            ctx->elapsed_ms = previous_elapsed_ms;
        } else {
            ctx->name = 0;
            ctx->current = 0;
            ctx->transitions = 0;
            ctx->transition_count = 0u;
            ctx->entered_ms = 0u;
            ctx->elapsed_ms = 0u;
        }
        if (!guard_was_reserved) sm_guard_release_reservation(ctx);
    }
    return sm_guard_leave(guard, ctx, transition_status);
}

static efw_status_t sm_transition_to_impl(efw_sm_context_t *ctx,
                                          const efw_state_def_t *target) {
    const efw_state_def_t *previous;
    const char *from_name;
    uint32_t time_in_state;
    efw_status_t s;
    if (!ctx || !sm_state_valid(ctx->current) || !sm_state_valid(target)) {
        return EFW_ERR_INVALID;
    }
    if (ctx->current == target) return EFW_OK;
    previous = ctx->current;
    from_name = efw_sm_current_state(ctx);
    time_in_state = efw_sm_time_in_state(ctx);
    /* 先退出旧状态，再进入新状态；进入失败时尽量恢复旧状态。 */
    s = sm_exit(ctx);
    if (s != EFW_OK) return s;
    ctx->current = target;
    s = sm_enter(ctx);
    if (s != EFW_OK) {
        ctx->current = previous;
        (void)sm_enter(ctx);
        return s;
    }
    if (g_sm_trace_callback) {
        g_sm_trace_callback(ctx, from_name, efw_sm_current_state(ctx), time_in_state, g_sm_trace_user);
    }
    return s;
}

efw_status_t efw_sm_transition_to(efw_sm_context_t *ctx, const efw_state_def_t *target) {
    efw_execution_guard_t *guard;
    efw_status_t lifecycle_status = sm_require_runtime();
    efw_status_t s;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ctx || !sm_state_valid(ctx->current) || !sm_state_valid(target)) {
        return EFW_ERR_INVALID;
    }
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    s = sm_guard_enter(ctx, &guard);
    if (s != EFW_OK) return s;
    s = sm_transition_to_impl(ctx, target);
    return sm_guard_leave(guard, ctx, s);
}

efw_status_t efw_sm_tick(efw_sm_context_t *ctx) {
    efw_status_t lifecycle_status = sm_require_runtime();
    efw_execution_guard_t *guard;
    efw_status_t guard_status;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!ctx || !ctx->current) return EFW_ERR_INVALID;
    guard_status = sm_guard_enter(ctx, &guard);
    if (guard_status != EFW_OK) return guard_status;
    const efw_state_def_t *state_at_entry = ctx->current;
    uint32_t entered_at = ctx->entered_ms;
    efw_status_t s = EFW_OK;
    if (ctx->current->on_tick) {
        s = ctx->current->on_tick(ctx->current->ctx);
        if (s != EFW_OK) return sm_guard_leave(guard, ctx, s);
    }
    if (ctx->current != state_at_entry) return sm_guard_leave(guard, ctx, EFW_OK);
    if (!ctx->transitions || ctx->transition_count == 0) {
        return sm_guard_leave(guard, ctx, EFW_OK);
    }
    uint32_t time_in_state = ctx->elapsed_ms - entered_at;
    int best_idx = -1;
    uint8_t best_prio = 0;
    /* on_tick 可以自行改变状态；一旦发生，当前 tick 不再评估旧状态规则。 */
    for (uint8_t i = 0; i < ctx->transition_count; ++i) {
        const efw_sm_transition_t *t = &ctx->transitions[i];
        if (t->priority < best_prio) continue;
        if (!sm_eval_transition(t, ctx, time_in_state)) continue;
        best_idx = (int)i;
        best_prio = t->priority;
    }
    if (best_idx >= 0) {
        const efw_sm_transition_t *t = &ctx->transitions[best_idx];
        if (t->action) {
            s = t->action();
            if (s != EFW_OK) return sm_guard_leave(guard, ctx, s);
        }
        s = sm_transition_to_impl(ctx, t->to);
        return sm_guard_leave(guard, ctx, s);
    }
    return sm_guard_leave(guard, ctx, EFW_OK);
}

const char *efw_sm_current_state(const efw_sm_context_t *ctx) {
    if (!ctx || !ctx->current) return "";
    return ctx->current->name;
}

const efw_state_def_t *efw_sm_current_def(const efw_sm_context_t *ctx) {
    if (!ctx) return 0;
    return ctx->current;
}

uint32_t efw_sm_time_in_state(const efw_sm_context_t *ctx) {
    if (!ctx) return 0;
    return ctx->elapsed_ms - ctx->entered_ms;
}

void efw_sm_set_elapsed(efw_sm_context_t *ctx, uint32_t elapsed_ms) {
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    efw_execution_guard_t *guard;
    if (!ctx || state == EFW_LIFECYCLE_RESET || state == EFW_LIFECYCLE_SAFE_STOP ||
        efw_platform_require_task_context() != EFW_OK) return;
    guard = sm_guard_for(ctx);
    if (guard && efw_execution_guard_try_acquire(guard, ctx) != EFW_OK) return;
    ctx->elapsed_ms = elapsed_ms;
    if (guard) (void)efw_execution_guard_release(guard, ctx);
}

efw_status_t efw_sm_set_transitions(efw_sm_context_t *ctx, const efw_sm_transition_t *transitions, uint8_t count) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!ctx) return EFW_ERR_INVALID;
    lifecycle_status = sm_validate_transitions(transitions, count);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_execution_guard_t *guard = sm_guard_for(ctx);
    if (guard) {
        lifecycle_status = efw_execution_guard_try_acquire(guard, ctx);
        if (lifecycle_status != EFW_OK) return lifecycle_status;
    }
    ctx->transitions = transitions;
    ctx->transition_count = count;
    return guard ? sm_guard_leave(guard, ctx, EFW_OK) : EFW_OK;
}

efw_status_t efw_sm_tick_handle(efw_sm_handle_t handle) {
    efw_sm_context_t *ctx;
    efw_status_t s = efw_sm_get_by_handle(handle, &ctx);
    if (s != EFW_OK) return s;
    return efw_sm_tick(ctx);
}

efw_status_t efw_sm_transition_to_handle(efw_sm_handle_t handle,
                                         const efw_state_def_t *target) {
    efw_sm_context_t *ctx;
    efw_status_t s = efw_sm_get_by_handle(handle, &ctx);
    if (s != EFW_OK) return s;
    return efw_sm_transition_to(ctx, target);
}

efw_status_t efw_sm_set_transitions_handle(efw_sm_handle_t handle,
                                            const efw_sm_transition_t *transitions,
                                            uint8_t count) {
    efw_sm_context_t *ctx;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_sm_get_by_handle(handle, &ctx);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    return efw_sm_set_transitions(ctx, transitions, count);
}

efw_status_t efw_sm_set_elapsed_handle(efw_sm_handle_t handle, uint32_t elapsed_ms) {
    efw_sm_context_t *ctx;
    efw_status_t s = sm_require_runtime();
    if (s != EFW_OK) return s;
    s = efw_sm_get_by_handle(handle, &ctx);
    if (s != EFW_OK) return s;
    efw_sm_set_elapsed(ctx, elapsed_ms);
    return EFW_OK;
}

efw_status_t efw_sm_current_state_handle(efw_sm_handle_t handle, const char **out_name) {
    efw_sm_context_t *ctx;
    efw_status_t s;
    if (!out_name) return EFW_ERR_INVALID;
    *out_name = 0;
    s = efw_sm_get_by_handle(handle, &ctx);
    if (s != EFW_OK) return s;
    *out_name = efw_sm_current_state(ctx);
    return EFW_OK;
}

efw_status_t efw_sm_current_def_handle(efw_sm_handle_t handle,
                                       const efw_state_def_t **out_state) {
    efw_sm_context_t *ctx;
    efw_status_t s;
    if (!out_state) return EFW_ERR_INVALID;
    *out_state = 0;
    s = efw_sm_get_by_handle(handle, &ctx);
    if (s != EFW_OK) return s;
    *out_state = efw_sm_current_def(ctx);
    return EFW_OK;
}

efw_status_t efw_sm_time_in_state_handle(efw_sm_handle_t handle,
                                         uint32_t *out_elapsed_ms) {
    efw_sm_context_t *ctx;
    efw_status_t s;
    if (!out_elapsed_ms) return EFW_ERR_INVALID;
    *out_elapsed_ms = 0u;
    s = efw_sm_get_by_handle(handle, &ctx);
    if (s != EFW_OK) return s;
    *out_elapsed_ms = efw_sm_time_in_state(ctx);
    return EFW_OK;
}

#endif
