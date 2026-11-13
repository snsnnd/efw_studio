#include "efw/platform/platform.h"
#include "efw/core/lifecycle.h"

static efw_platform_ops_t g_platform_ops;
static bool g_platform_initialized;

efw_status_t efw_platform_init(const efw_platform_ops_t *ops)
{
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    if (!ops || !ops->time_ms || !ops->time_us || !ops->critical_enter ||
        !ops->critical_exit || !ops->memory_barrier || !ops->in_isr) {
        return EFW_ERR_INVALID;
    }
    if ((ops->cycle_counter == 0) != (ops->cycle_counter_hz == 0u)) {
        return EFW_ERR_INVALID;
    }
    g_platform_ops = *ops;
    g_platform_initialized = true;
    return EFW_OK;
}

void efw_platform_reset(void)
{
    if (efw_platform_require_task_context() != EFW_OK) return;
    g_platform_ops = (efw_platform_ops_t){ 0 };
    g_platform_initialized = false;
}

bool efw_platform_is_initialized(void)
{
    return g_platform_initialized;
}

uint32_t efw_platform_time_ms(void)
{
    return g_platform_initialized ? g_platform_ops.time_ms(g_platform_ops.user) : 0u;
}

uint32_t efw_platform_time_us(void)
{
    return g_platform_initialized ? g_platform_ops.time_us(g_platform_ops.user) : 0u;
}

uint32_t efw_platform_cycle_counter(void)
{
    return (g_platform_initialized && g_platform_ops.cycle_counter) ?
        g_platform_ops.cycle_counter(g_platform_ops.user) : 0u;
}

uint32_t efw_platform_cycle_counter_hz(void)
{
    return g_platform_initialized ? g_platform_ops.cycle_counter_hz : 0u;
}

efw_platform_critical_state_t efw_platform_critical_enter(void)
{
    return g_platform_initialized ?
        g_platform_ops.critical_enter(g_platform_ops.user) : 0u;
}

void efw_platform_critical_exit(efw_platform_critical_state_t state)
{
    if (g_platform_initialized) {
        g_platform_ops.critical_exit(g_platform_ops.user, state);
    }
}

void efw_platform_memory_barrier(void)
{
    if (g_platform_initialized) {
        g_platform_ops.memory_barrier(g_platform_ops.user);
    }
}

bool efw_platform_in_isr(void)
{
    return g_platform_initialized ? g_platform_ops.in_isr(g_platform_ops.user) : false;
}

efw_status_t efw_platform_require_task_context(void)
{
    return (g_platform_initialized && g_platform_ops.in_isr(g_platform_ops.user))
        ? EFW_ERR_INVALID_STATE
        : EFW_OK;
}

efw_status_t efw_platform_fault_action(efw_platform_fault_action_t action)
{
    uint32_t raw_action = (uint32_t)action;

    if (!g_platform_initialized) return EFW_ERR_NOT_READY;
    if (raw_action > (uint32_t)EFW_PLATFORM_FAULT_REQUEST_RESET) {
        return EFW_ERR_INVALID;
    }
    if (!g_platform_ops.fault_action) return EFW_ERR_UNSUPPORTED;
    return g_platform_ops.fault_action(action, g_platform_ops.user);
}

efw_status_t efw_platform_apply_fault_policy(const efw_platform_fault_policy_t *policy)
{
    if (!policy || policy->enabled == 0u) return EFW_OK;
    if (policy->enabled != 1u) return EFW_ERR_INVALID;
    return efw_platform_fault_action(policy->action);
}
