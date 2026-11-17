#ifndef EFW_EXECUTION_GUARD_H
#define EFW_EXECUTION_GUARD_H

#include "efw/core/common.h"

#include <stdatomic.h>

/**
 * @brief Non-blocking guard for one borrowed execution owner.
 *
 * This is an execution-ownership primitive, not a general queue or an MPMC
 * container. The owner token is an identity value supplied by the caller; EFW
 * never dereferences it. A caller that cannot acquire the guard must return
 * EFW_ERR_BUSY rather than spin or block. Initialization and owner changes are
 * configuration-time operations and require external quiescence.
 *
 * try_acquire() re-checks the owner after winning the atomic flag, so an owner
 * can safely change the identity (or retire a slot by initializing it with a
 * private token) while a stale caller is trying to acquire it.
 */
typedef struct {
    atomic_flag busy;
    const void *owner;
    uint8_t initialized;
} efw_execution_guard_t;

/** @brief Initialize a guard with a non-NULL borrowed owner token. */
efw_status_t efw_execution_guard_init(efw_execution_guard_t *guard,
                                      const void *owner);

/** @brief Try to enter without waiting; returns EFW_ERR_BUSY when held. */
efw_status_t efw_execution_guard_try_acquire(efw_execution_guard_t *guard,
                                             const void *owner);

/** @brief Release a guard held by the configured owner. */
efw_status_t efw_execution_guard_release(efw_execution_guard_t *guard,
                                         const void *owner);

#endif
