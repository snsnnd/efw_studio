#ifndef EFW_LIFECYCLE_H
#define EFW_LIFECYCLE_H

#include "efw/core/common.h"

/** @brief EFW runtime lifecycle. */
typedef enum {
    EFW_LIFECYCLE_RESET = 0,
    EFW_LIFECYCLE_CONFIGURING,
    EFW_LIFECYCLE_FROZEN,
    EFW_LIFECYCLE_RUNNING,
    EFW_LIFECYCLE_MAINTENANCE,
    EFW_LIFECYCLE_SAFE_STOP
} efw_lifecycle_state_t;

/** @brief Reset the lifecycle state before a new efw_init() sequence. */
efw_status_t efw_lifecycle_init(void);

/** @brief Return the current lifecycle state. */
efw_lifecycle_state_t efw_lifecycle_get_state(void);

/**
 * @brief Return the current initialization epoch.
 *
 * The value changes on every lifecycle reset sequence and is never zero after
 * initialization. It wraps from UINT32_MAX to 1. Generated/runtime handle
 * caches can store this value and discard cached numeric handles when it
 * changes.
 */
uint32_t efw_lifecycle_get_epoch(void);

/**
 * @brief Apply one valid lifecycle transition.
 *
 * Valid transitions are RESET -> CONFIGURING -> FROZEN -> RUNNING ->
 * MAINTENANCE -> SAFE_STOP. Other transitions return EFW_ERR_INVALID_STATE.
 */
efw_status_t efw_lifecycle_transition(efw_lifecycle_state_t next_state);

/**
 * @brief Require the runtime to be in its mutable configuration state.
 *
 * This is used by central registration and binding configuration paths. RESET
 * returns EFW_ERR_NOT_READY; FROZEN and later return EFW_ERR_FROZEN.
 */
efw_status_t efw_lifecycle_require_configuring(void);

#endif
