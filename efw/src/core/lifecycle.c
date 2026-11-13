#include "efw/core/lifecycle.h"
#include "efw/platform/platform.h"

static efw_lifecycle_state_t g_lifecycle_state = EFW_LIFECYCLE_RESET;
static uint32_t g_lifecycle_epoch;

static bool valid_transition(efw_lifecycle_state_t from, efw_lifecycle_state_t to)
{
    switch (from) {
    case EFW_LIFECYCLE_RESET:
        return to == EFW_LIFECYCLE_CONFIGURING;
    case EFW_LIFECYCLE_CONFIGURING:
        return to == EFW_LIFECYCLE_FROZEN;
    case EFW_LIFECYCLE_FROZEN:
        return to == EFW_LIFECYCLE_RUNNING;
    case EFW_LIFECYCLE_RUNNING:
        return to == EFW_LIFECYCLE_MAINTENANCE;
    case EFW_LIFECYCLE_MAINTENANCE:
        return to == EFW_LIFECYCLE_SAFE_STOP;
    case EFW_LIFECYCLE_SAFE_STOP:
        return false;
    default:
        return false;
    }
}

efw_status_t efw_lifecycle_init(void)
{
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    g_lifecycle_epoch++;
    if (g_lifecycle_epoch == 0u) g_lifecycle_epoch = 1u;
    g_lifecycle_state = EFW_LIFECYCLE_RESET;
    return EFW_OK;
}

efw_lifecycle_state_t efw_lifecycle_get_state(void)
{
    return g_lifecycle_state;
}

uint32_t efw_lifecycle_get_epoch(void)
{
    return g_lifecycle_epoch;
}

efw_status_t efw_lifecycle_transition(efw_lifecycle_state_t next_state)
{
    efw_status_t safe_state_status;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    if (!valid_transition(g_lifecycle_state, next_state)) {
        return EFW_ERR_INVALID_STATE;
    }
    if (next_state == EFW_LIFECYCLE_SAFE_STOP && efw_platform_is_initialized()) {
        safe_state_status = efw_platform_fault_action(EFW_PLATFORM_FAULT_SAFE_STATE);
        if (safe_state_status != EFW_OK && safe_state_status != EFW_ERR_UNSUPPORTED) {
            g_lifecycle_state = EFW_LIFECYCLE_SAFE_STOP;
            return safe_state_status;
        }
    }
    g_lifecycle_state = next_state;
    return EFW_OK;
}

efw_status_t efw_lifecycle_require_configuring(void)
{
    if (g_lifecycle_state == EFW_LIFECYCLE_CONFIGURING) {
        return EFW_OK;
    }
    if (g_lifecycle_state == EFW_LIFECYCLE_RESET) {
        return EFW_ERR_NOT_READY;
    }
    return EFW_ERR_FROZEN;
}
