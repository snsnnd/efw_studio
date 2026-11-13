#include "efw/core/execution_guard.h"

efw_status_t efw_execution_guard_init(efw_execution_guard_t *guard,
                                      const void *owner)
{
    if (!guard || !owner) {
        return EFW_ERR_INVALID;
    }

    /* Initialization is a configuration/quiescence operation. Clearing the
     * atomic flag here also makes a zero-filled caller-owned object usable. */
    atomic_flag_clear_explicit(&guard->busy, memory_order_release);
    guard->owner = owner;
    guard->initialized = 1u;
    return EFW_OK;
}

efw_status_t efw_execution_guard_try_acquire(efw_execution_guard_t *guard,
                                             const void *owner)
{
    if (!guard || !guard->initialized || !owner) {
        return EFW_ERR_INVALID;
    }
    if (guard->owner != owner) {
        return EFW_ERR_INVALID_STATE;
    }
    if (atomic_flag_test_and_set_explicit(&guard->busy, memory_order_acquire)) {
        return EFW_ERR_BUSY;
    }
    return EFW_OK;
}

efw_status_t efw_execution_guard_release(efw_execution_guard_t *guard,
                                         const void *owner)
{
    bool was_busy;

    if (!guard || !guard->initialized || !owner) {
        return EFW_ERR_INVALID;
    }
    if (guard->owner != owner) {
        return EFW_ERR_INVALID_STATE;
    }

    /* Restore a clear flag after an erroneous second release so a bookkeeping
     * error cannot permanently brick the guard. */
    was_busy = atomic_flag_test_and_set_explicit(&guard->busy,
                                                  memory_order_acquire);
    atomic_flag_clear_explicit(&guard->busy, memory_order_release);
    return was_busy ? EFW_OK : EFW_ERR_INVALID_STATE;
}
