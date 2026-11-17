#include "efw/core/execution_guard.h"

efw_status_t efw_execution_guard_init(efw_execution_guard_t *guard,
                                      const void *owner)
{
    if (!guard || !owner) {
        return EFW_ERR_INVALID;
    }

    /* Initialization is a configuration/quiescence operation.  Publish the
     * owner/initialized fields before clearing the flag so a concurrent
     * acquirer that wins the flag necessarily observes the new identity.
     * This also makes a zero-filled caller-owned object usable. */
    guard->owner = owner;
    guard->initialized = 1u;
    atomic_flag_clear_explicit(&guard->busy, memory_order_release);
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
    /* Re-validate after winning the flag: a concurrent retire/re-init may
     * have changed the owner between the fast check above and the acquire.
     * The acquire synchronizes with the release that cleared the flag, so the
     * new owner/initialized values are visible here. */
    if (!guard->initialized || guard->owner != owner) {
        atomic_flag_clear_explicit(&guard->busy, memory_order_release);
        return EFW_ERR_INVALID_STATE;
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
