#ifndef EFW_PLATFORM_H
#define EFW_PLATFORM_H

#include "efw/core/common.h"

/** @brief Opaque value returned by critical-section enter and passed to exit. */
typedef uint32_t efw_platform_critical_state_t;

typedef uint32_t (*efw_platform_time_ms_fn_t)(void *user);
typedef uint32_t (*efw_platform_time_us_fn_t)(void *user);
/** @brief Optional free-running uint32 cycle counter; subtraction is wrap-safe. */
typedef uint32_t (*efw_platform_cycle_counter_fn_t)(void *user);
typedef efw_platform_critical_state_t (*efw_platform_critical_enter_fn_t)(void *user);
typedef void (*efw_platform_critical_exit_fn_t)(void *user,
                                                efw_platform_critical_state_t state);
typedef void (*efw_platform_memory_barrier_fn_t)(void *user);
typedef bool (*efw_platform_isr_query_fn_t)(void *user);

/** @brief Bounded backend-owned actions for fault escalation. */
typedef enum {
    EFW_PLATFORM_FAULT_SAFE_STATE = 0,
    EFW_PLATFORM_FAULT_WATCHDOG_TRIP,
    EFW_PLATFORM_FAULT_REQUEST_RESET
} efw_platform_fault_action_t;

/**
 * @brief Execute one backend-owned fault action.
 *
 * The callback must be bounded and context-safe for the caller. It owns the
 * actual safe-output/watchdog/reset implementation; EFW performs no I/O or
 * formatting. SAFE_STATE must be idempotent in the backend.
 */
typedef efw_status_t (*efw_platform_fault_action_fn_t)(
    efw_platform_fault_action_t action,
    void *user);

/** @brief Optional bounded action policy owned by a fault observer. */
typedef struct {
    efw_platform_fault_action_t action;
    uint8_t enabled;
} efw_platform_fault_policy_t;

/**
 * @brief Platform services required by the deterministic core.
 *
 * The callbacks are borrowed and copied into the runtime during
 * efw_platform_init(). The user context remains owned by the platform backend.
 */
typedef struct {
    efw_platform_time_ms_fn_t time_ms;
    efw_platform_time_us_fn_t time_us;
    efw_platform_critical_enter_fn_t critical_enter;
    efw_platform_critical_exit_fn_t critical_exit;
    efw_platform_memory_barrier_fn_t memory_barrier;
    efw_platform_isr_query_fn_t in_isr;
    void *user;
    efw_platform_fault_action_fn_t fault_action;
    /* Optional runtime measurement source.  A non-NULL counter must have a
     * non-zero frequency; the counter interval must be less than 2^32 cycles. */
    efw_platform_cycle_counter_fn_t cycle_counter;
    uint32_t cycle_counter_hz;
} efw_platform_ops_t;

/** @brief Install platform services while the runtime is CONFIGURING. */
efw_status_t efw_platform_init(const efw_platform_ops_t *ops);

/** @brief Clear the installed platform services during efw_init(). */
void efw_platform_reset(void);

/** @brief Return whether platform services have been installed. */
bool efw_platform_is_initialized(void);

/** @brief Read the platform monotonic millisecond clock. */
uint32_t efw_platform_time_ms(void);

/** @brief Read the platform monotonic microsecond clock. */
uint32_t efw_platform_time_us(void);

/** @brief Read the optional free-running platform cycle counter. */
uint32_t efw_platform_cycle_counter(void);

/** @brief Return the cycle-counter frequency, or zero when cycle sampling is disabled. */
uint32_t efw_platform_cycle_counter_hz(void);

/**
 * @brief Enter and leave the platform critical section.
 *
 * The backend implementation must be bounded, non-blocking on the target,
 * and support nesting by the same execution context. ISR callers may use this
 * boundary only for the short fixed-size critical sections documented by the
 * individual API.
 */
efw_platform_critical_state_t efw_platform_critical_enter(void);
void efw_platform_critical_exit(efw_platform_critical_state_t state);

/** @brief Execute the platform memory-ordering hook. */
void efw_platform_memory_barrier(void);

/** @brief Query whether the current execution context is an ISR. */
bool efw_platform_in_isr(void);

/**
 * @brief Require a non-ISR execution context for ordinary control-plane APIs.
 *
 * Before a platform backend is installed there is no ISR query available, so
 * the helper conservatively permits configuration calls.  Once installed, an
 * ISR caller receives EFW_ERR_INVALID_STATE and must use an explicit ISR API.
 */
efw_status_t efw_platform_require_task_context(void);

/** @brief Invoke one optional backend-owned fault action. */
efw_status_t efw_platform_fault_action(efw_platform_fault_action_t action);

/**
 * @brief Apply one optional fault policy.
 *
 * A disabled or NULL policy is a no-op. An enabled policy invokes exactly one
 * backend action and returns that action's status unchanged. The helper does
 * not change lifecycle state or format diagnostics.
 */
efw_status_t efw_platform_apply_fault_policy(const efw_platform_fault_policy_t *policy);

#endif
