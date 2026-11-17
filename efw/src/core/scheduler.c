#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/lifecycle.h"
#include "internal/scheduler.h"
#include "efw/module/module.h"
#include "efw/core/diagnostic.h"
#include "internal/registry.h"
#include "efw/platform/platform.h"
#include "scheduler_internal.h"
#include <stdatomic.h>

#if EFW_ENABLE_SCHEDULER

/**
 * @brief 任务运行时槽位数组池
 * 存放所有任务的运行时状态、调度统计信息；编译期静态分配，无malloc。
 * 有效任务范围：g_slots[0 ... g_task_n‑1]，其余为空闲槽位
 */
static efw_scheduler_slot_t g_slots[EFW_MAX_SCHEDULER_TASKS];

/** @brief 当前已注册的有效任务数量 */
static size_t g_task_n;

/** @brief 模块初始化标记，1：已执行 efw_scheduler_init；0：未初始化 */
static uint8_t g_initialized;

/**
 * @brief 运行保护标志
 * 1：正在执行 efw_scheduler_tick() 或者 efw_scheduler_enumerate()
 * 此时禁止注册/注销/暂停/恢复任务，防止任务数组被篡改。
 * 注意：仅软件逻辑标记，**不提供中断互斥保护**。
 */
static _Atomic(uint8_t) g_running;

/** @brief 是否至少执行过一次 tick；用于新注册任务计算首次释放时间基准 */
static uint8_t g_has_tick;

/** @brief 上一次tick记录的毫秒时间戳，作为新注册任务时间参考 */
static uint32_t g_last_tick_ms;
static uint16_t g_task_order[EFW_MAX_SCHEDULER_TASKS];

/** @brief 外部注入：获取系统毫秒单调时钟回调；为NULL则使用tick入参elapsed_ms */
static efw_scheduler_time_ms_fn_t g_time_ms;

/** @brief 外部注入：获取系统微秒单调时钟回调；为NULL则不统计任务运行耗时 */
static efw_scheduler_time_us_fn_t g_time_us;

/** @brief 时间回调的用户私有上下文，原样透传给 g_time_ms / g_time_us */
static void* g_time_user;

/** @brief Trace追踪回调；任务开始、结束时触发；传NULL关闭trace功能 */
static efw_scheduler_trace_fn_t g_trace;

/** @brief Trace回调的用户私有上下文，原样透传给 g_trace */
static void* g_trace_user;
static uint8_t g_trace_dispatching;
static efw_scheduler_fault_fn_t g_fault_handler;
static void *g_fault_user;
static uint8_t g_fault_dispatching;
static efw_scheduler_fault_policy_t g_fault_policy;
static efw_handle_slot_t g_task_handle_slots[EFW_MAX_SCHEDULER_TASKS];
static efw_handle_registry_t g_task_handles;
static efw_status_t scheduler_slot_from_handle(efw_scheduler_handle_t handle,
                                               efw_scheduler_slot_t **out_slot);


/* 计数器饱和，避免长期运行后统计值回绕成很小的数字。 */
static uint32_t saturating_add_u32(uint32_t value, uint32_t increment) {
    return increment > UINT32_MAX - value ? UINT32_MAX : value + increment;
}

static uint32_t absolute_difference_u32(uint32_t left, uint32_t right)
{
    return left >= right ? left - right : right - left;
}

static uint32_t saturating_mul_u32(uint32_t value, uint32_t factor)
{
    return value > UINT32_MAX / factor ? UINT32_MAX : value * factor;
}

static uint32_t millis_to_microseconds(uint32_t milliseconds)
{
    return saturating_mul_u32(milliseconds, 1000u);
}

static uint32_t cycles_to_microseconds(uint32_t cycles, uint16_t cycles_per_us,
                                       uint32_t frequency_hz)
{
    uint64_t scaled;
    uint64_t microseconds;

    /* Common case: the platform reports an integer number of cycles per
     * microsecond (1/72/168 MHz...).  A 32-bit divide is enough and avoids
     * the compiler runtime helper on Cortex-M. */
    if (cycles_per_us != 0u) {
        uint32_t value = cycles / (uint32_t)cycles_per_us;
        if ((cycles % (uint32_t)cycles_per_us) != 0u && value != UINT32_MAX) {
            ++value;
        }
        return value;
    }
    if (frequency_hz == 0u) return 0u;
    scaled = (uint64_t)cycles * 1000000u;
    microseconds = (scaled + frequency_hz - 1u) / frequency_hz;
    return microseconds > UINT32_MAX ? UINT32_MAX : (uint32_t)microseconds;
}

/* Derive the integral cycles/us divider once per tick. */
static uint16_t scheduler_cycles_per_us_for(uint32_t frequency_hz)
{
    if (frequency_hz == 0u || (frequency_hz % 1000000u) != 0u) return 0u;
    {
        uint32_t value = frequency_hz / 1000000u;
        return value > UINT16_MAX ? 0u : (uint16_t)value;
    }
}

static efw_status_t scheduler_require_control(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (atomic_load_explicit(&g_running, memory_order_acquire) != 0u) {
        return EFW_ERR_NOT_READY;
    }
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    return state == EFW_LIFECYCLE_SAFE_STOP ? EFW_ERR_INVALID_STATE : EFW_OK;
}

static efw_status_t scheduler_require_tickable_state(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_MAINTENANCE || state == EFW_LIFECYCLE_SAFE_STOP
        ? EFW_ERR_INVALID_STATE
        : EFW_OK;
}

/* Unregister is a quiescent cleanup operation: CONFIGURING, or a stopped
 * MAINTENANCE/SAFE_STOP boundary where no tick can run concurrently. */
static efw_status_t scheduler_require_unregister(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_CONFIGURING
        || state == EFW_LIFECYCLE_MAINTENANCE
        || state == EFW_LIFECYCLE_SAFE_STOP
        ? EFW_OK
        : EFW_ERR_INVALID_STATE;
}

static efw_status_t scheduler_require_tickable(void)
{
    /* Tick is the scheduler's bounded execution entry point and may be driven
     * by a platform timer ISR; only the control-plane APIs require task context. */
    return scheduler_require_tickable_state();
}

/* Caller owns the platform critical section.  All current callers already
 * hold it, including the ISR request path; avoid a nested enter/exit pair. */
static void scheduler_set_release_pending_locked(efw_scheduler_slot_t *slot)
{
    slot->release_pending = 1u;
    efw_platform_memory_barrier();
}

static bool scheduler_take_release_pending(efw_scheduler_slot_t *slot)
{
    efw_platform_critical_state_t critical_state = efw_platform_critical_enter();
    bool pending = slot->release_pending != 0u;
    if (pending) {
        slot->release_pending = 0u;
        efw_platform_memory_barrier();
    }
    efw_platform_critical_exit(critical_state);
    return pending;
}

static bool scheduler_try_begin(void)
{
    uint8_t expected = 0u;
    return atomic_compare_exchange_strong_explicit(&g_running, &expected, 1u,
                                                   memory_order_acq_rel,
                                                   memory_order_acquire);
}

static void scheduler_end(void)
{
    atomic_store_explicit(&g_running, 0u, memory_order_release);
}

static bool scheduler_try_begin_write(efw_platform_critical_state_t *out_state)
{
    if (!out_state) return false;
    *out_state = efw_platform_critical_enter();
    if (scheduler_try_begin()) return true;
    efw_platform_critical_exit(*out_state);
    return false;
}

static void scheduler_end_write(efw_platform_critical_state_t state)
{
    scheduler_end();
    efw_platform_critical_exit(state);
}

static void scheduler_emit_trace(const char *event,
                                 const efw_scheduler_slot_t *slot,
                                 efw_status_t status,
                                 uint32_t now_ms)
{
    efw_scheduler_trace_fn_t trace = g_trace;
    if (!trace) return;
    g_trace_dispatching = 1u;
    trace(event, slot, status, now_ms, g_trace_user);
    g_trace_dispatching = 0u;
}

static void scheduler_emit_fault(const efw_scheduler_fault_event_t *event)
{
    efw_scheduler_fault_fn_t handler = g_fault_handler;
    if (!handler || !event || g_fault_dispatching) return;
    g_fault_dispatching = 1u;
    handler(event, g_fault_user);
    g_fault_dispatching = 0u;
}

// 注册 canonical descriptor 前校验静态定义是否合法，拦截非法参数。
static efw_status_t validate_descriptor(const efw_scheduler_task_descriptor_t *task) {
    if (!task || !task->fn) return EFW_ERR_INVALID;
    if (!efw_name_valid(task->name) || task->config.period_ms == 0 ||
        task->config.period_ms > (uint32_t)INT32_MAX) return EFW_ERR_RANGE;
    if (task->config.criticality > EFW_MODULE_CRITICALITY_SAFETY ||
        task->config.overrun_policy > EFW_MODULE_OVERRUN_FAIL_TICK ||
        task->config.callback_failure_policy > EFW_MODULE_CALLBACK_FAILURE_RECORD) {
        return EFW_ERR_RANGE;
    }
    /*
        !task->name：任务名字为空指针，框架靠名字查找任务、打印诊断日志，不允许无名任务。
        task->config.period_ms == 0：周期为 0，不能做周期调度。
        task->config.period_ms > INT32_MAX：周期不能大于 INT32_MAX ms。
    */
    return EFW_OK;
}

/* 清理槽位中的运行时状态；任务定义按值内嵌，这里仅清空字段，不涉及释放。 */
static void clear_slot(efw_scheduler_slot_t *slot) {
    slot->def.name = 0;
    slot->def.fn = 0;
    slot->def.ctx = 0;
    slot->def.config.period_ms = 0;
    slot->def.config.deadline_ms = 0;
    slot->def.config.budget_us = 0;
    slot->def.config.criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT;
    slot->def.config.overrun_policy = EFW_MODULE_OVERRUN_RECORD;
    slot->def.config.callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK;
    slot->next_release_ms = 0;
    slot->last_exec_ms = 0;
    slot->run_count = 0;
    slot->missed_releases = 0;
    slot->overrun_count = 0;
    slot->deadline_miss_count = 0;
    slot->last_deadline_lateness_ms = 0;
    slot->max_deadline_lateness_ms = 0;
    slot->last_start_lateness_ms = 0;
    slot->max_start_lateness_ms = 0;
    slot->last_jitter_ms = 0;
    slot->max_jitter_ms = 0;
    slot->last_runtime_us = 0;
    slot->max_runtime_us = 0;
    slot->last_runtime_cycles = 0;
    slot->max_runtime_cycles = 0;
    slot->effective_budget_us = 0u;
    slot->effective_deadline_us = 0u;
    slot->active = 0;
    slot->release_pending = 0;
    slot->callback_failure_count = 0;
    slot->last_callback_status = EFW_OK;
    slot->escalation_count = 0;
}

static efw_scheduler_slot_t *scheduler_slot_at(size_t order_index)
{
    return &g_slots[g_task_order[order_index]];
}

/* Caller owns g_running while resetting the static scheduler state. */
static efw_status_t scheduler_initialize_state(void)
{
    efw_status_t s;

    /* A direct Scheduler reinitialization is also a bounded teardown of the
     * current task table.  Remove Scheduler-owned dependency edges before the
     * borrowed task names are cleared.  During the normal efw_init() path the
     * lifecycle epoch has already changed and efw_dependency_init() has
     * cleared the graph, so avoid dereferencing names from the old epoch. */
    if (g_initialized && efw_handle_registry_is_current(&g_task_handles)) {
        for (size_t i = 0; i < g_task_n; ++i) {
            efw_scheduler_slot_t *slot = scheduler_slot_at(i);
            if (slot->def.name) {
                (void)efw_dependency_remove_for_dependent(
                    EFW_DEPENDENCY_SCHEDULER, slot->def.name);
            }
        }
    }
    g_task_n = 0;
    g_has_tick = 0;
    g_last_tick_ms = 0;
    g_time_ms = 0;
    g_time_us = 0;
    g_time_user = 0;
    g_trace = 0;
    g_trace_user = 0;
    g_trace_dispatching = 0u;
    g_fault_handler = 0;
    g_fault_user = 0;
    g_fault_dispatching = 0u;
    g_fault_policy = (efw_scheduler_fault_policy_t){ 0 };
    for (size_t i = 0; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        clear_slot(&g_slots[i]);
        g_task_order[i] = 0u;
    }
    s = efw_handle_registry_init(&g_task_handles, g_task_handle_slots,
                                 EFW_MAX_SCHEDULER_TASKS,
                                 EFW_HANDLE_TAG_SCHEDULER);
    if (s == EFW_OK) g_initialized = 1;
    return s;
}

// 初始化调度器
efw_status_t efw_scheduler_init(void) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    efw_platform_critical_state_t critical_state;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    efw_status_t s = scheduler_initialize_state();
    scheduler_end_write(critical_state);
    return s;
}


static efw_status_t scheduler_register_descriptor_at_impl(
    const efw_scheduler_task_descriptor_t *task,
    uint32_t first_release_ms,
    bool active)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t s;

    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    /* 运行时保护：tick/enumerate 执行中禁止注册，注册本身也独占任务表。 */

    if (!g_initialized) {
        s = scheduler_initialize_state();
        if (s != EFW_OK) {
            scheduler_end_write(critical_state);
            return s;
        }
    }

    for (size_t i = 0; i < g_task_n; ++i) {
        efw_scheduler_slot_t *slot = scheduler_slot_at(i);
        if (efw_name_eq(slot->def.name, task->name)) {
            efw_diag_set(EFW_ERR_ALREADY_EXISTS, "scheduler", task->name,
                         "duplicate task name");
            scheduler_end_write(critical_state);
            return EFW_ERR_ALREADY_EXISTS;
        }
    }

    if (g_task_n >= EFW_MAX_SCHEDULER_TASKS) {
        efw_diag_set(EFW_ERR_FULL, "scheduler", task->name, "task pool full");
        scheduler_end_write(critical_state);
        return EFW_ERR_FULL;
    }

    size_t slot_index = EFW_MAX_SCHEDULER_TASKS;
    for (size_t i = 0; i < EFW_MAX_SCHEDULER_TASKS; ++i) {
        if (!g_slots[i].def.fn) {
            slot_index = i;
            break;
        }
    }
    if (slot_index >= EFW_MAX_SCHEDULER_TASKS) {
        scheduler_end_write(critical_state);
        return EFW_ERR_FULL;
    }

    s = efw_handle_registry_attach(&g_task_handles, &g_slots[slot_index]);
    if (s != EFW_OK) {
        scheduler_end_write(critical_state);
        return s;
    }
    clear_slot(&g_slots[slot_index]);
    /* 按值拷贝 canonical descriptor；借用指针本身不复制对象。 */
    g_slots[slot_index].def = *task;
    g_slots[slot_index].effective_budget_us = task->config.budget_us != 0u
        ? task->config.budget_us
        : millis_to_microseconds(task->config.period_ms);
    g_slots[slot_index].effective_deadline_us = millis_to_microseconds(
        task->config.deadline_ms != 0u
            ? task->config.deadline_ms
            : task->config.period_ms);
    g_slots[slot_index].next_release_ms = first_release_ms;
    g_slots[slot_index].active = active ? 1u : 0u;
    g_task_order[g_task_n++] = (uint16_t)slot_index;

    scheduler_end_write(critical_state);
    return EFW_OK;
}

efw_status_t efw_scheduler_register_descriptor(
    const efw_scheduler_task_descriptor_t *task)
{
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    uint32_t first_release_ms;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;

    /* 默认采用“注册后一个周期”作为首次释放点，避免注册瞬间突发执行。 */
    first_release_ms = task ? task->config.period_ms : 0u;
    if (task && g_time_ms) {
        first_release_ms = g_time_ms(g_time_user) + task->config.period_ms;
    } else if (task && g_has_tick) {
        first_release_ms = g_last_tick_ms + task->config.period_ms;
    }
    return efw_scheduler_register_descriptor_at(task, first_release_ms);
}

efw_status_t efw_scheduler_register_descriptor_at(
    const efw_scheduler_task_descriptor_t *task,
    uint32_t first_release_ms)
{
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    efw_status_t s;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    s = validate_descriptor(task);
    if (s != EFW_OK) return s;
    return scheduler_register_descriptor_at_impl(task, first_release_ms, true);
}

/* Internal Module bridge variant: insert the task paused, then let the owner
 * resume it after all fallible setup (dependencies, handle publication) has
 * succeeded.  A concurrent tick therefore cannot run a half-registered
 * bridge, and a later failure cleanup leaves no active orphan. */
efw_status_t efw_scheduler_register_descriptor_paused(
    const efw_scheduler_task_descriptor_t *task)
{
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    uint32_t first_release_ms;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    lifecycle_status = validate_descriptor(task);
    if (lifecycle_status != EFW_OK) return lifecycle_status;

    first_release_ms = task->config.period_ms;
    if (g_time_ms) {
        first_release_ms = g_time_ms(g_time_user) + task->config.period_ms;
    } else if (g_has_tick) {
        first_release_ms = g_last_tick_ms + task->config.period_ms;
    }
    return scheduler_register_descriptor_at_impl(task, first_release_ms, false);
}

// 注销任务
efw_status_t efw_scheduler_unregister(const char *name) {
    efw_status_t lifecycle_status = scheduler_require_unregister();
    efw_platform_critical_state_t critical_state;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    if (efw_platform_require_task_context() != EFW_OK) {
        scheduler_end_write(critical_state);
        return EFW_ERR_INVALID_STATE;
    }
    // 在运行时禁止操作；注销本身也独占任务表。

    for (size_t i = 0; i < g_task_n; ++i) {
        efw_scheduler_slot_t *slot = scheduler_slot_at(i);
        if (efw_name_eq(slot->def.name, name)) {
            if (efw_dependency_has_dependents(EFW_DEPENDENCY_SCHEDULER, name)) {
                scheduler_end_write(critical_state);
                return EFW_ERR_BUSY;
            }
            (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_SCHEDULER, name);
            (void)efw_handle_registry_detach(&g_task_handles, slot);
            clear_slot(slot);
            for (size_t j = i; j + 1u < g_task_n; ++j) {
                g_task_order[j] = g_task_order[j + 1u];
            }
            g_task_n--;
            scheduler_end_write(critical_state);
            return EFW_OK;
        }
    }
    scheduler_end_write(critical_state);
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_scheduler_order_tasks(const efw_scheduler_handle_t *handles,
                                      size_t count)
{
    uint16_t ordered_slots[EFW_MAX_SCHEDULER_TASKS];
    efw_platform_critical_state_t critical_state;
    efw_status_t s = efw_lifecycle_require_configuring();
    size_t next = 0u;
    if (s != EFW_OK) return s;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (count > EFW_MAX_SCHEDULER_TASKS || (count && !handles)) return EFW_ERR_INVALID;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;

    /* Validate the complete permutation before changing any execution order. */
    for (size_t i = 0; i < count; ++i) {
        efw_scheduler_slot_t *slot;
        s = scheduler_slot_from_handle(handles[i], &slot);
        if (s != EFW_OK) {
            scheduler_end_write(critical_state);
            return s;
        }
        ordered_slots[i] = (uint16_t)(slot - g_slots);
        for (size_t j = 0; j < i; ++j) {
            if (ordered_slots[j] == ordered_slots[i]) {
                scheduler_end_write(critical_state);
                return EFW_ERR_INVALID;
            }
        }
    }
    for (size_t i = 0; i < g_task_n; ++i) {
        for (size_t j = 0; j < count; ++j) {
            if (g_task_order[i] == ordered_slots[j]) {
                g_task_order[i] = ordered_slots[next++];
                break;
            }
        }
    }
    scheduler_end_write(critical_state);
    return EFW_OK;
}

// 暂停任务
efw_status_t efw_scheduler_pause(const char *name) {
    efw_status_t lifecycle_status = scheduler_require_control();
    efw_platform_critical_state_t critical_state;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    if (efw_platform_require_task_context() != EFW_OK) {
        scheduler_end_write(critical_state);
        return EFW_ERR_INVALID_STATE;
    }

    for (size_t i = 0; i < g_task_n; ++i) {
        efw_scheduler_slot_t *slot = scheduler_slot_at(i);
        if (efw_name_eq(slot->def.name, name)) {
            slot->active = 0;
            // 激活状态调为0
            scheduler_end_write(critical_state);
            return EFW_OK;
        }
    }
    scheduler_end_write(critical_state);
    return EFW_ERR_NOT_FOUND;
}

// 恢复任务
efw_status_t efw_scheduler_resume(const char *name) {
    efw_status_t lifecycle_status = scheduler_require_control();
    efw_platform_critical_state_t critical_state;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    if (efw_platform_require_task_context() != EFW_OK) {
        scheduler_end_write(critical_state);
        return EFW_ERR_INVALID_STATE;
    }

    for (size_t i = 0; i < g_task_n; ++i) {
        efw_scheduler_slot_t *slot = scheduler_slot_at(i);
        if (efw_name_eq(slot->def.name, name)) {
            if (slot->active) {
                scheduler_end_write(critical_state);
                return EFW_OK;
            }
            slot->active = 1;

            scheduler_set_release_pending_locked(slot);
            // 强制更新next_release_ms为当前 tick 时间 + 周期，重置调度计时
            // 防止补跑过去错过的周期
            scheduler_end_write(critical_state);
            return EFW_OK;
        }
    }
    scheduler_end_write(critical_state);
    return EFW_ERR_NOT_FOUND;
}

static efw_status_t scheduler_slot_from_handle(efw_scheduler_handle_t handle,
                                                efw_scheduler_slot_t **out_slot) {
    const void *object;
    efw_status_t s;
    uintptr_t address;
    uintptr_t base;
    uintptr_t end;
    if (!out_slot) return EFW_ERR_INVALID;
    *out_slot = 0;
    s = efw_handle_registry_resolve(&g_task_handles, handle, &object);
    if (s != EFW_OK) return s;
    address = (uintptr_t)object;
    base = (uintptr_t)&g_slots[0];
    end = base + sizeof(g_slots);
    if (address < base || address >= end ||
        ((address - base) % sizeof(g_slots[0])) != 0u) {
        return EFW_ERR_INVALID_HANDLE;
    }
    *out_slot = &g_slots[(address - base) / sizeof(g_slots[0])];
    return (*out_slot)->def.fn ? EFW_OK : EFW_ERR_INVALID_HANDLE;
}

efw_status_t efw_scheduler_pause_handle(efw_scheduler_handle_t handle) {
    efw_scheduler_slot_t *slot;
    efw_platform_critical_state_t critical_state;
    efw_status_t s;
    s = scheduler_require_control();
    if (s != EFW_OK) return s;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    s = scheduler_slot_from_handle(handle, &slot);
    if (s != EFW_OK) {
        scheduler_end_write(critical_state);
        return s;
    }
    slot->active = 0;
    scheduler_end_write(critical_state);
    return EFW_OK;
}

efw_status_t efw_scheduler_resume_handle(efw_scheduler_handle_t handle) {
    efw_scheduler_slot_t *slot;
    efw_platform_critical_state_t critical_state;
    efw_status_t s;
    s = scheduler_require_control();
    if (s != EFW_OK) return s;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    s = scheduler_slot_from_handle(handle, &slot);
    if (s != EFW_OK) {
        scheduler_end_write(critical_state);
        return s;
    }
    if (slot->active) {
        scheduler_end_write(critical_state);
        return EFW_OK;
    }
    slot->active = 1;
    scheduler_set_release_pending_locked(slot);
    scheduler_end_write(critical_state);
    return EFW_OK;
}

efw_status_t efw_scheduler_request_release(efw_scheduler_handle_t handle) {
    efw_scheduler_slot_t *slot;
    efw_platform_critical_state_t critical_state;
    efw_status_t s = scheduler_require_tickable_state();
    if (s != EFW_OK) return s;
    if (!efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    critical_state = efw_platform_critical_enter();
    s = scheduler_slot_from_handle(handle, &slot);
    if (s == EFW_OK) scheduler_set_release_pending_locked(slot);
    efw_platform_critical_exit(critical_state);
    if (s != EFW_OK) return s;
    return EFW_OK;
}

// 调度器的核心
efw_status_t efw_scheduler_tick(uint32_t elapsed_ms) {
    uint32_t now_ms;
    efw_status_t lifecycle_status = scheduler_require_tickable();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!scheduler_try_begin()) return EFW_ERR_NOT_READY;
    if (!g_initialized) {
        scheduler_end();
        return EFW_ERR_NOT_READY;
    }

    /* 时间基准：有外部时钟源用绝对时间；否则把每次 tick 的增量累加成
     * 虚拟绝对时间——若直接用增量当 now_ms，任务在首次追赶后永远无法到期。 */
    if (g_time_ms) {
        now_ms = g_time_ms(g_time_user);
        g_last_tick_ms = now_ms;
    } else {
        g_last_tick_ms += elapsed_ms;
        now_ms = g_last_tick_ms;
    }
    g_has_tick = 1;
    // 标记已经执行过 tick，新注册任务可以以此作为时间基准
    // 进入运行态
    /* 原子运行标记阻止 tick/enumerate 重入；配置表仍禁止在回调期间修改。 */

    /* 频率与换算因子在整个 tick 内不变：只查询/推导一次，任务循环不再
     * 重复调用平台函数，也不会受平台在注册后重新初始化影响。 */
    uint32_t cycle_counter_hz = efw_platform_cycle_counter_hz();
    uint16_t tick_cycles_per_us = scheduler_cycles_per_us_for(cycle_counter_hz);
    bool cycle_measurement = cycle_counter_hz != 0u;

    for (size_t i = 0; i < g_task_n; ++i) {
        // 开始执行任务表

        efw_scheduler_slot_t *slot = scheduler_slot_at(i);

        if (!slot->active) continue;
        // 未激活，继续下一个任务

        /* 一个 tick 内所有任务共享同一时间快照，避免时间源推进造成
         * 同一轮调度的任务看到不同 now_ms。 */
        if (scheduler_take_release_pending(slot)) {
            slot->next_release_ms = now_ms;
            // 周期基于理论到期时刻，不跟随任务结束时间，虽然当次运行可能推迟，但不会导致越跑越慢，后续的运行周期更固定
        }

        /* Wrap-safe uint32 subtraction viewed as int32: correct for a task
         * that is at most INT32_MAX ms (~24.8 days) late.  A larger gap is
         * outside the supported scheduling horizon and reads as not-yet-due. */
        int32_t lateness = (int32_t)(now_ms - slot->next_release_ms);
        // 当前时间 − 任务下次到期时间。
        if (lateness < 0) continue;
        // 没到执行时间，跳过本次任务

        /* 如果 tick 迟到多个周期，只执行一次，把其余释放记为 skipped。 */
        uint32_t skipped = (uint32_t)lateness / slot->def.config.period_ms;
        slot->missed_releases = saturating_add_u32(slot->missed_releases, skipped);

        if (slot->run_count != 0u) {
            slot->last_jitter_ms = absolute_difference_u32(
                (uint32_t)lateness, slot->last_start_lateness_ms);
            if (slot->last_jitter_ms > slot->max_jitter_ms) {
                slot->max_jitter_ms = slot->last_jitter_ms;
            }
        } else {
            slot->last_jitter_ms = 0u;
        }
        slot->last_start_lateness_ms = (uint32_t)lateness;
        if (slot->last_start_lateness_ms > slot->max_start_lateness_ms) {
            slot->max_start_lateness_ms = slot->last_start_lateness_ms;
        }
        // 记录本次任务迟到多少 ms，更新最大迟到统计

        slot->next_release_ms += (skipped + 1u) * slot->def.config.period_ms;
        // 计算下一次到期时间：跳过已经错过的skipped个周期，再前进 1 个周期

        slot->last_exec_ms = now_ms;
        slot->run_count = saturating_add_u32(slot->run_count, 1u);
        // 上一次执行时间并计数

        scheduler_emit_trace("scheduler.task.begin", slot, EFW_OK, now_ms);
        // 开启 trace 时，抛出任务开始事件，可以做日志、性能观测

        uint32_t start_us = 0u;
        uint32_t start_cycles = 0u;
        if (cycle_measurement) {
            start_cycles = efw_platform_cycle_counter();
        } else if (g_time_us) {
            start_us = g_time_us(g_time_user);
        }
        efw_status_t callback_status = slot->def.fn(slot->def.ctx);
        efw_status_t s = callback_status;
        bool fail_tick = false;
        slot->last_callback_status = callback_status;
        if (callback_status != EFW_OK) {
            slot->callback_failure_count = saturating_add_u32(
                slot->callback_failure_count, 1u);
        }
        if (cycle_measurement) {
            slot->last_runtime_cycles = efw_platform_cycle_counter() - start_cycles;
            slot->last_runtime_us = cycles_to_microseconds(
                slot->last_runtime_cycles, tick_cycles_per_us,
                cycle_counter_hz);
        } else {
            slot->last_runtime_cycles = 0u;
            slot->last_runtime_us = g_time_us ?
                (g_time_us(g_time_user) - start_us) : 0u;
        }
        if (slot->last_runtime_us > slot->max_runtime_us) {
            slot->max_runtime_us = slot->last_runtime_us;
        }
        if (slot->last_runtime_cycles > slot->max_runtime_cycles) {
            slot->max_runtime_cycles = slot->last_runtime_cycles;
        }
        // 执行用户任务回调，测量运行耗时

        /* Registration cached these limits; the tick only does 32-bit
         * saturating arithmetic, avoiding 64-bit multiply/divide helpers. */
        uint32_t budget_us = slot->effective_budget_us;
        bool budget_overrun = slot->last_runtime_us > budget_us;
        if (budget_overrun) {
            slot->overrun_count = saturating_add_u32(slot->overrun_count, 1u);
        }

        uint32_t deadline_us = slot->effective_deadline_us;
        uint32_t elapsed_to_completion_us = saturating_add_u32(
            millis_to_microseconds(slot->last_start_lateness_ms),
            slot->last_runtime_us);
        bool deadline_missed = elapsed_to_completion_us > deadline_us;
        uint8_t fault_flags = 0u;
        efw_status_t fault_status = EFW_OK;
        if (callback_status != EFW_OK) {
            fault_flags |= EFW_SCHEDULER_FAULT_CALLBACK_FAILURE;
            fault_status = callback_status;
        }
        if (budget_overrun) {
            fault_flags |= EFW_SCHEDULER_FAULT_BUDGET_OVERRUN;
            if (fault_status == EFW_OK) fault_status = EFW_ERR_DEADLINE;
        }
        if (deadline_missed) {
            fault_flags |= EFW_SCHEDULER_FAULT_DEADLINE_MISS;
            if (fault_status == EFW_OK) fault_status = EFW_ERR_DEADLINE;
        }
        if (deadline_missed) {
            uint32_t lateness_us = elapsed_to_completion_us - deadline_us;
            uint32_t lateness_ms = lateness_us > UINT32_MAX - 999u
                ? UINT32_MAX
                : (lateness_us + 999u) / 1000u;
            slot->deadline_miss_count = saturating_add_u32(slot->deadline_miss_count, 1u);
            slot->last_deadline_lateness_ms = lateness_ms;
            if (lateness_ms > slot->max_deadline_lateness_ms) {
                slot->max_deadline_lateness_ms = lateness_ms;
            }
        } else {
            slot->last_deadline_lateness_ms = 0u;
        }

        efw_status_t policy_status = EFW_OK;
        bool safety_escalation = slot->def.config.criticality == EFW_MODULE_CRITICALITY_SAFETY &&
            (callback_status != EFW_OK || budget_overrun || deadline_missed);
        if (safety_escalation) {
            fault_flags |= EFW_SCHEDULER_FAULT_SAFETY_ESCALATION;
            slot->escalation_count = saturating_add_u32(slot->escalation_count, 1u);
            policy_status = callback_status != EFW_OK ? callback_status : EFW_ERR_DEADLINE;
            fail_tick = true;
        } else if (callback_status != EFW_OK) {
            switch ((efw_module_callback_failure_policy_t)slot->def.config.callback_failure_policy) {
            case EFW_MODULE_CALLBACK_FAILURE_PAUSE_TASK:
                slot->active = 0u;
                break;
            case EFW_MODULE_CALLBACK_FAILURE_RECORD:
                break;
            case EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK:
            default:
                policy_status = callback_status;
                fail_tick = true;
                break;
            }
        }

        if (!safety_escalation && (budget_overrun || deadline_missed)) {
            switch ((efw_module_overrun_policy_t)slot->def.config.overrun_policy) {
            case EFW_MODULE_OVERRUN_SKIP_NEXT:
                slot->next_release_ms += slot->def.config.period_ms;
                slot->missed_releases = saturating_add_u32(slot->missed_releases, 1u);
                break;
            case EFW_MODULE_OVERRUN_FAIL_TICK:
                policy_status = EFW_ERR_DEADLINE;
                fail_tick = true;
                break;
            case EFW_MODULE_OVERRUN_RECORD:
            default:
                break;
            }
        }

        if (s == EFW_OK && policy_status != EFW_OK) s = policy_status;
        if (fault_flags != 0u) {
            efw_status_t action_status = EFW_OK;
            if ((g_fault_policy.action.enabled != 0u) &&
                ((fault_flags & g_fault_policy.trigger_flags) != 0u)) {
                action_status = efw_platform_apply_fault_policy(
                    &g_fault_policy.action);
                if (action_status != EFW_OK) {
                    efw_diag_set(action_status, "scheduler", slot->def.name,
                                 "fault action failed");
                }
            }
            efw_scheduler_fault_event_t fault_event = {
                slot, fault_status, now_ms, fault_flags, action_status
            };
            scheduler_emit_fault(&fault_event);
        }
        scheduler_emit_trace("scheduler.task.end", slot, s, now_ms);
        // 结束 trace

        if (fail_tick) {
            efw_diag_set(s, "scheduler", slot->def.name, "task failed");
            scheduler_end();
            return s;
        }
    }
    scheduler_end();
    return EFW_OK;
}

// 获取注册任务数量
uint32_t efw_scheduler_task_count(void) {
    return efw_platform_require_task_context() == EFW_OK &&
        g_initialized && efw_handle_registry_is_current(&g_task_handles)
        ? (uint32_t)g_task_n : 0u;
}

// 判读这个任务是否注册
efw_status_t efw_scheduler_get(const char *name, const efw_scheduler_slot_t **out_slot) {
    if (!out_slot) return EFW_ERR_INVALID;
    *out_slot = 0;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    if (!g_initialized || !efw_handle_registry_is_current(&g_task_handles)) {
        return EFW_ERR_NOT_READY;
    }
    for (size_t i = 0; i < g_task_n; ++i) {
        efw_scheduler_slot_t *slot = scheduler_slot_at(i);
        if (efw_name_eq(slot->def.name, name)) {
            *out_slot = slot;
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_scheduler_get_handle(const char *name, efw_scheduler_handle_t *out_handle) {
    const efw_scheduler_slot_t *slot;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_scheduler_get(name, &slot);
    if (s != EFW_OK) return s;
    return efw_handle_registry_get(&g_task_handles, slot, out_handle);
}

efw_status_t efw_scheduler_get_by_handle(efw_scheduler_handle_t handle,
                                          const efw_scheduler_slot_t **out_slot) {
    efw_scheduler_slot_t *slot;
    efw_status_t s;
    if (!out_slot) return EFW_ERR_INVALID;
    *out_slot = 0;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    s = scheduler_slot_from_handle(handle, &slot);
    if (s != EFW_OK) return s;
    *out_slot = slot;
    return EFW_OK;
}

/**
 * @brief 遍历所有已注册任务，调用用户回调
 * @param callback 遍历回调函数，接收slot指针与user上下文，不能为NULL
 * @param user 用户自定义上下文，透传给callback
 * @note 复用原子运行标记：tick运行时直接返回；遍历期间禁止调用
 * register/unregister/pause/resume/tick。
 * @note 回调内拿到的是原始slot指针；禁止在回调中执行会修改任务表的接口
 */
void efw_scheduler_enumerate(efw_scheduler_enumerate_fn callback, void* user) {
    // 回调为空 或者 tick正在执行，直接返回，不执行遍历
    if (!callback || !g_initialized ||
        efw_platform_require_task_context() != EFW_OK ||
        !efw_handle_registry_is_current(&g_task_handles) ||
        !scheduler_try_begin()) return;

    // 置保护标记，锁住任务表，禁止外部修改任务、禁止进入tick
    // 按注册顺序遍历全部有效任务
    for (size_t i = 0; i < g_task_n; ++i) {
        callback(scheduler_slot_at(i), user);
    }
    // 遍历完成，释放保护标记
    scheduler_end();
}


/**
 * @brief 设置调度器时间源回调，提供ms/us时间。
 * @param time_ms 毫秒回调，传NULL则使用tick入参elapsed_ms
 * @param time_us 微秒回调，传NULL关闭任务耗时统计
 * @param user 透传给时间回调的用户上下文
 * @retval EFW_OK 设置成功
 * @retval EFW_ERR_NOT_READY tick正在运行 或者 已经存在注册任务，禁止修改时间源
 * @note 必须在尚未注册任何任务的初始化阶段调用；运行时切换时间源会破坏任务时间戳
 */
efw_status_t efw_scheduler_set_time_providers(efw_scheduler_time_ms_fn_t time_ms,
    efw_scheduler_time_us_fn_t time_us,
    void* user) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    efw_platform_critical_state_t critical_state;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    // 调度正在运行时禁止并发修改；已有任务时更换时间基准仍然禁止。
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    if (!g_initialized) {
        efw_status_t s = scheduler_initialize_state();
        if (s != EFW_OK) {
            scheduler_end_write(critical_state);
            return s;
        }
    }
    if (g_task_n != 0u) {
        scheduler_end_write(critical_state);
        return EFW_ERR_NOT_READY;
    }

    g_time_ms = time_ms;
    g_time_us = time_us;
    g_time_user = user;
    scheduler_end_write(critical_state);
    return EFW_OK;
}

efw_status_t efw_scheduler_set_fault_handler(efw_scheduler_fault_fn_t handler,
                                             void *user)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t s;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    if (g_fault_dispatching) {
        scheduler_end_write(critical_state);
        return EFW_ERR_NOT_READY;
    }
    if (!g_initialized) {
        s = scheduler_initialize_state();
        if (s != EFW_OK) {
            scheduler_end_write(critical_state);
            return s;
        }
    }
    g_fault_handler = handler;
    g_fault_user = user;
    scheduler_end_write(critical_state);
    return EFW_OK;
}

efw_status_t efw_scheduler_set_fault_policy(const efw_scheduler_fault_policy_t *policy)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t s;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();

    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (policy) {
        if (policy->action.enabled > 1u ||
            (policy->trigger_flags & (uint8_t)~EFW_SCHEDULER_FAULT_ALL) != 0u) {
            return EFW_ERR_RANGE;
        }
        if (policy->action.enabled != 0u &&
            (uint32_t)policy->action.action >
                (uint32_t)EFW_PLATFORM_FAULT_REQUEST_RESET) {
            return EFW_ERR_RANGE;
        }
        if (policy->action.enabled != 0u && policy->trigger_flags == 0u) {
            return EFW_ERR_RANGE;
        }
    }
    if (!scheduler_try_begin_write(&critical_state)) return EFW_ERR_NOT_READY;
    if (!g_initialized) {
        s = scheduler_initialize_state();
        if (s != EFW_OK) {
            scheduler_end_write(critical_state);
            return s;
        }
    }
    g_fault_policy = policy ? *policy : (efw_scheduler_fault_policy_t){ 0 };
    scheduler_end_write(critical_state);
    return EFW_OK;
}

/**
 * @brief 设置trace事件钩子，接收任务begin/end事件；callback传NULL关闭trace
 * @param callback trace回调函数
 * @param user 用户上下文，透传给trace回调
 * @note 该兼容 API 仍不能在 tick/trace 回调期间修改；调用方应在配置阶段设置。
 */
void efw_scheduler_set_trace_callback(efw_scheduler_trace_fn_t callback, void* user) {
    efw_platform_critical_state_t critical_state;
    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_CONFIGURING ||
        efw_platform_require_task_context() != EFW_OK) return;
    if (!scheduler_try_begin_write(&critical_state)) return;
    if (g_trace_dispatching) {
        scheduler_end_write(critical_state);
        return;
    }
    g_trace = callback;
    g_trace_user = user;
    scheduler_end_write(critical_state);
}

#endif
