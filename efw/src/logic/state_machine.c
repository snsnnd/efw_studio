#include <string.h>
#include "efw/core/config.h"
#include "efw/core/lifecycle.h"
#include "efw/logic.h"
#include "efw/platform/platform.h"

#if EFW_ENABLE_STATE_MACHINE

static efw_sm_trace_fn_t g_sm_trace_callback;
static void *g_sm_trace_user;

static bool sm_name_valid(const char *name)
{
    return name != 0 && name[0] != '\0';
}

static efw_status_t sm_require_runtime(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_SAFE_STOP ? EFW_ERR_INVALID_STATE : EFW_OK;
}

static bool sm_state_valid(const efw_state_def_t *state)
{
    return state && sm_name_valid(state->name);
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

/* 状态机上下文本身由应用拥有；这里只操作值，不保存全局指针。 */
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

static int sm_eval_transition(const efw_sm_transition_t *t, const efw_sm_context_t *ctx, uint32_t time_in_state) {
    /* timeout 和 condition 是 OR 关系；from=NULL 表示全局转移。 */
    if (t->from && t->from != ctx->current) return 0;
    if (t->timeout_ms > 0 && time_in_state >= t->timeout_ms) return 1;
    if (t->condition && t->condition()) return 1;
    return 0;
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
    bool had_context;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!ctx || !sm_name_valid(name) || !sm_state_valid(initial)) return EFW_ERR_INVALID;
    efw_status_t transition_status = sm_validate_transitions(transitions, count);
    if (transition_status != EFW_OK) return transition_status;
    had_context = ctx->current != 0;
    if (had_context) {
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
        if (had_context) {
            ctx->name = previous_name;
            ctx->current = previous_current;
            ctx->transitions = previous_transitions;
            ctx->transition_count = previous_transition_count;
            ctx->entered_ms = previous_entered_ms;
            ctx->elapsed_ms = previous_elapsed_ms;
        } else {
            *ctx = (efw_sm_context_t){ 0 };
        }
    }
    return transition_status;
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
    efw_status_t lifecycle_status = sm_require_runtime();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ctx || !sm_state_valid(ctx->current) || !sm_state_valid(target)) {
        return EFW_ERR_INVALID;
    }
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    return sm_transition_to_impl(ctx, target);
}

efw_status_t efw_sm_tick(efw_sm_context_t *ctx) {
    efw_status_t lifecycle_status = sm_require_runtime();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!ctx || !ctx->current) return EFW_ERR_INVALID;
    const efw_state_def_t *state_at_entry = ctx->current;
    uint32_t entered_at = ctx->entered_ms;
    efw_status_t s = EFW_OK;
    if (ctx->current->on_tick) {
        s = ctx->current->on_tick(ctx->current->ctx);
        if (s != EFW_OK) return s;
    }
    if (ctx->current != state_at_entry) return EFW_OK;
    if (!ctx->transitions || ctx->transition_count == 0) {
        return EFW_OK;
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
            if (s != EFW_OK) return s;
        }
        return sm_transition_to_impl(ctx, t->to);
    }
    return EFW_OK;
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
    if (!ctx || state == EFW_LIFECYCLE_RESET || state == EFW_LIFECYCLE_SAFE_STOP ||
        efw_platform_require_task_context() != EFW_OK) return;
    ctx->elapsed_ms = elapsed_ms;
}

efw_status_t efw_sm_set_transitions(efw_sm_context_t *ctx, const efw_sm_transition_t *transitions, uint8_t count) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!ctx) return EFW_ERR_INVALID;
    lifecycle_status = sm_validate_transitions(transitions, count);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    ctx->transitions = transitions;
    ctx->transition_count = count;
    return EFW_OK;
}

#endif
