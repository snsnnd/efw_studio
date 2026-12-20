#ifndef EFW_CORE_SCHEDULER_H
#define EFW_CORE_SCHEDULER_H

#include "efw/core/common.h"
#include "efw/core/handle.h"
#include "efw/core/task.h"
#include "efw/platform/platform.h"

#ifndef EFW_MAX_SCHEDULER_TASKS
#define EFW_MAX_SCHEDULER_TASKS 16
#endif

/** @brief Compatibility aliases for the canonical task definitions. */
typedef efw_task_config_t efw_scheduler_task_config_t;
typedef efw_task_descriptor_t efw_scheduler_task_descriptor_t;

/** @brief Monotonic millisecond clock provider. */
typedef uint32_t (*efw_scheduler_time_ms_fn_t)(void *user);

/** @brief Monotonic microsecond clock provider. */
typedef uint32_t (*efw_scheduler_time_us_fn_t)(void *user);

/** @brief Runtime slot and scheduler statistics. */
typedef struct {
    efw_scheduler_task_descriptor_t def;
    uint32_t next_release_ms;
    uint32_t last_exec_ms;
    uint32_t run_count;
    uint32_t missed_releases;
    uint32_t overrun_count;
    uint32_t deadline_miss_count;
    uint32_t last_deadline_lateness_ms;
    uint32_t max_deadline_lateness_ms;
    uint32_t last_start_lateness_ms;
    uint32_t max_start_lateness_ms;
    uint32_t last_jitter_ms;
    uint32_t max_jitter_ms;
    uint32_t last_runtime_us;
    uint32_t max_runtime_us;
    uint32_t last_runtime_cycles;
    uint32_t max_runtime_cycles;
    uint32_t effective_budget_us;
    uint32_t effective_deadline_us;
    uint8_t active;
    volatile uint8_t release_pending;
    uint32_t callback_failure_count;
    efw_status_t last_callback_status;
    uint32_t escalation_count;
} efw_scheduler_slot_t;

/** @brief Numeric scheduler task handle; zero is invalid. */
typedef efw_handle_t efw_scheduler_handle_t;

/** @brief Scheduler fault flags delivered to the configured owner. */
typedef enum {
    EFW_SCHEDULER_FAULT_CALLBACK_FAILURE = 1u << 0,
    EFW_SCHEDULER_FAULT_BUDGET_OVERRUN = 1u << 1,
    EFW_SCHEDULER_FAULT_DEADLINE_MISS = 1u << 2,
    EFW_SCHEDULER_FAULT_SAFETY_ESCALATION = 1u << 3
} efw_scheduler_fault_flag_t;

/* Compatibility names used by existing board task tables. */
#define EFW_SCHEDULER_CRITICALITY_BEST_EFFORT EFW_TASK_CRITICALITY_BEST_EFFORT
#define EFW_SCHEDULER_CRITICALITY_NORMAL EFW_TASK_CRITICALITY_NORMAL
#define EFW_SCHEDULER_CRITICALITY_SAFETY EFW_TASK_CRITICALITY_SAFETY
#define EFW_SCHEDULER_OVERRUN_RECORD EFW_TASK_OVERRUN_RECORD
#define EFW_SCHEDULER_OVERRUN_SKIP_NEXT EFW_TASK_OVERRUN_SKIP_NEXT
#define EFW_SCHEDULER_OVERRUN_FAIL_TICK EFW_TASK_OVERRUN_FAIL_TICK
#define EFW_SCHEDULER_CALLBACK_FAILURE_FAIL_TICK EFW_TASK_CALLBACK_FAILURE_FAIL_TICK
#define EFW_SCHEDULER_CALLBACK_FAILURE_PAUSE_TASK EFW_TASK_CALLBACK_FAILURE_PAUSE_TASK
#define EFW_SCHEDULER_CALLBACK_FAILURE_RECORD EFW_TASK_CALLBACK_FAILURE_RECORD

#define EFW_SCHEDULER_FAULT_ALL \
    ((uint8_t)(EFW_SCHEDULER_FAULT_CALLBACK_FAILURE | \
               EFW_SCHEDULER_FAULT_BUDGET_OVERRUN | \
               EFW_SCHEDULER_FAULT_DEADLINE_MISS | \
               EFW_SCHEDULER_FAULT_SAFETY_ESCALATION))

/** @brief One bounded scheduler fault-to-platform-action route. */
typedef struct {
    uint8_t trigger_flags;
    efw_platform_fault_policy_t action;
} efw_scheduler_fault_policy_t;

/** @brief Read-only scheduler fault event. */
typedef struct {
    const efw_scheduler_slot_t *slot;
    efw_status_t status;
    uint32_t now_ms;
    uint8_t flags;
    efw_status_t action_status;
} efw_scheduler_fault_event_t;

/** @brief Application-owned observer for scheduler fault escalation. */
typedef void (*efw_scheduler_fault_fn_t)(
    const efw_scheduler_fault_event_t *event,
    void *user);

/** @brief Read-only task enumeration callback. */
typedef void (*efw_scheduler_enumerate_fn)(
    const efw_scheduler_slot_t *slot,
    void *user);

/** @brief Scheduler trace callback. */
typedef void (*efw_scheduler_trace_fn_t)(
    const char *event,
    const efw_scheduler_slot_t *slot,
    efw_status_t status,
    uint32_t now_ms,
    void *user);

#ifdef __cplusplus
extern "C" {
#endif

efw_status_t efw_scheduler_init(void);
efw_status_t efw_scheduler_register_descriptor(
    const efw_scheduler_task_descriptor_t *task);
efw_status_t efw_scheduler_register_descriptor_at(
    const efw_scheduler_task_descriptor_t *task,
    uint32_t first_release_ms);
efw_status_t efw_scheduler_unregister(const char *name);
efw_status_t efw_scheduler_pause(const char *name);
efw_status_t efw_scheduler_resume(const char *name);
efw_status_t efw_scheduler_tick(uint32_t elapsed_ms);
uint32_t efw_scheduler_task_count(void);
efw_status_t efw_scheduler_get(
    const char *name,
    const efw_scheduler_slot_t **out_slot);
efw_status_t efw_scheduler_get_handle(
    const char *name,
    efw_scheduler_handle_t *out_handle);
efw_status_t efw_scheduler_get_by_handle(
    efw_scheduler_handle_t handle,
    const efw_scheduler_slot_t **out_slot);
efw_status_t efw_scheduler_pause_handle(efw_scheduler_handle_t handle);
efw_status_t efw_scheduler_resume_handle(efw_scheduler_handle_t handle);
efw_status_t efw_scheduler_request_release(efw_scheduler_handle_t handle);
void efw_scheduler_enumerate(
    efw_scheduler_enumerate_fn callback,
    void *user);
efw_status_t efw_scheduler_set_time_providers(
    efw_scheduler_time_ms_fn_t time_ms,
    efw_scheduler_time_us_fn_t time_us,
    void *user);
efw_status_t efw_scheduler_set_fault_handler(
    efw_scheduler_fault_fn_t handler,
    void *user);
efw_status_t efw_scheduler_set_fault_policy(
    const efw_scheduler_fault_policy_t *policy);
void efw_scheduler_set_trace_callback(
    efw_scheduler_trace_fn_t callback,
    void *user);

#ifdef __cplusplus
}
#endif

#endif
