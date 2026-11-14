/**
 * @file    module_registry.c
 * @brief   Module (模块生命周期层) 注册表实现
 *
 * 管理模块的完整生命周期 (init→start→poll→stop)，
 * 提供单模块操作和批量操作 (init_all/start_all/poll_all)。
 * 由 EFW_ENABLE_MODULE 宏控制编译。
 *
 * =========================================================================
 * 模块生命周期
 * =========================================================================
 *
 *   init ──→ start ──→ poll (循环) ──→ stop
 *
 *   ① init  : 初始化 (分配资源、注册子组件) → init_all 启动时调用一次
 *   ② start : 启动 (使能中断/DMA/定时器) → start_all 跟随 init_all
 *   ③ poll  : 轮询 (感知→决策→执行的主循环) → poll_all 在 while(1) 中反复调用
 *   ④ stop  : 停止 (关闭中断、释放资源、安全保存) → 按需逐个调用
 *
 * =========================================================================
 * 典型主循环
 * =========================================================================
 *
 *   efw_init();
 *   // 注册 HAL→COMM→SENSOR→ACTUATOR→ALGO→MODULE
 *   efw_module_init_all();
 *   efw_module_start_all();
 *   while (1) { efw_module_poll_all(); }  // ★ 核心驱动循环
 */

#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "internal/registry.h"
#include "efw/core/execution_guard.h"
#include "internal/module_registry.h"
#include "efw/platform/platform.h"
#include <stdatomic.h>

#if EFW_ENABLE_SCHEDULER
#include "../core/scheduler_internal.h"
#endif

#if EFW_ENABLE_MODULE

static const efw_module_ops_t *g_module_default_pool[EFW_MAX_MODULES];
static const efw_module_ops_t **g_modules = g_module_default_pool;
static size_t g_module_cap = EFW_MAX_MODULES;
static size_t g_module_n;
static efw_module_lifecycle_state_t g_module_states[EFW_MAX_MODULES];
static efw_handle_slot_t g_module_handle_slots[EFW_MAX_MODULES];
static efw_handle_registry_t g_module_handles;
static size_t g_module_order[EFW_MAX_MODULES];
static uint8_t g_module_order_used[EFW_MAX_MODULES];
static size_t g_module_order_n;
static _Atomic(uint8_t) g_module_poll_dispatching;
static _Atomic(uint8_t) g_module_enumerating;
static uint8_t g_module_execution_owner;
static efw_execution_guard_t g_module_execution_guard = {
    ATOMIC_FLAG_INIT,
    &g_module_execution_owner,
    1u
};
static efw_platform_fault_policy_t g_module_fault_policy;
#if EFW_ENABLE_SCHEDULER
static efw_scheduler_handle_t g_module_scheduler_handles[EFW_MAX_MODULES];
static efw_scheduler_task_descriptor_t g_module_scheduler_tasks[EFW_MAX_MODULES];
#endif

/* A new efw_init() epoch invalidates the old handle registry before the
 * framework rebuilds the Module table.  Within the same epoch, however,
 * clearing a populated table would leave callers and Scheduler bridges with
 * borrowed pointers to unowned Module descriptors. */
static efw_status_t module_registry_require_resettable(void)
{
    if (efw_handle_registry_is_current(&g_module_handles) && g_module_n != 0u) {
        return EFW_ERR_BUSY;
    }
    return EFW_OK;
}

static efw_status_t module_registry_require_task_context(void)
{
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    return atomic_load_explicit(&g_module_enumerating, memory_order_acquire) != 0u
        ? EFW_ERR_BUSY : EFW_OK;
}

static efw_status_t module_registry_require_current(void)
{
    return efw_handle_registry_is_current(&g_module_handles)
        ? EFW_OK : EFW_ERR_NOT_READY;
}

/*
 * One Module execution owner covers lifecycle callbacks and poll callbacks.
 * Scheduler-owned poll enters the same guard as a manually pumped Module, so
 * a second execution path cannot overlap or recursively change lifecycle
 * state.  Control operations that collide with an active poll retain the
 * historical NOT_READY result used by Scheduler pause/stop coordination;
 * re-entry from a lifecycle callback reports BUSY.
 */
static efw_status_t module_execution_begin(bool poll_owner)
{
    efw_status_t status;

    if (!poll_owner &&
        atomic_load_explicit(&g_module_poll_dispatching,
                             memory_order_acquire) != 0u) {
        return EFW_ERR_NOT_READY;
    }
    status = efw_execution_guard_try_acquire(&g_module_execution_guard,
                                             &g_module_execution_owner);
    if (status == EFW_OK) {
        if (poll_owner) {
            atomic_store_explicit(&g_module_poll_dispatching, 1u,
                                  memory_order_release);
        }
        return EFW_OK;
    }
    if (atomic_load_explicit(&g_module_poll_dispatching,
                             memory_order_acquire) != 0u) {
        return poll_owner ? EFW_ERR_BUSY : EFW_ERR_NOT_READY;
    }
    return status;
}

static efw_status_t module_execution_end(bool poll_owner,
                                         efw_status_t operation_status)
{
    efw_status_t release_status;

    if (poll_owner) {
        atomic_store_explicit(&g_module_poll_dispatching, 0u,
                              memory_order_release);
    }
    release_status = efw_execution_guard_release(&g_module_execution_guard,
                                                 &g_module_execution_owner);
    return release_status == EFW_OK ? operation_status : release_status;
}

static efw_status_t module_require_runtime(bool allow_safe_stop)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (module_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (module_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    if (state == EFW_LIFECYCLE_SAFE_STOP && !allow_safe_stop) {
        return EFW_ERR_INVALID_STATE;
    }
    return EFW_OK;
}

/* NULL 生命周期回调代表该阶段不需要动作，而不是错误。 */
static efw_status_t module_call(const efw_module_ops_t *ops, efw_status_t (*fn)(void *ctx)) {
    return fn ? fn(ops->ctx) : EFW_OK;
}

static void module_report_fault(const efw_module_ops_t *ops,
                                const char *phase,
                                efw_status_t status)
{
    efw_status_t action_status;

    if (!ops || status == EFW_OK) return;
    action_status = efw_platform_apply_fault_policy(&g_module_fault_policy);
    if (action_status != EFW_OK) {
        efw_diag_set(action_status, "module", ops->name, "fault action failed");
    }
    if (ops->fault) ops->fault(phase, status, ops->ctx);
}

#if EFW_ENABLE_SCHEDULER
static efw_status_t module_scheduler_set_active(const efw_module_ops_t *module,
                                                 bool active);
static efw_status_t module_find_scheduler_binding(const efw_module_ops_t *module,
                                                   efw_scheduler_handle_t *out_handle);
static efw_status_t module_register_scheduler_task(
    const efw_module_ops_t *module,
    const efw_module_config_t *schedule,
    efw_scheduler_handle_t *out_handle);

static void module_scheduler_task_clear(size_t index)
{
    memset(&g_module_scheduler_tasks[index], 0,
           sizeof(g_module_scheduler_tasks[index]));
}
#endif

static efw_status_t module_index_for_ops(const efw_module_ops_t *ops, size_t *out_index)
{
    if (!ops || !out_index) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_module_n; ++i) {
        if (g_modules[i] == ops) {
            *out_index = i;
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

static bool module_has_dependency(size_t dependent_index, size_t dependency_index)
{
    return efw_dependency_has_edge(
        EFW_DEPENDENCY_MODULE, g_modules[dependent_index]->name,
        EFW_DEPENDENCY_MODULE, g_modules[dependency_index]->name);
}

/* Stable topological order: priority remains the tie-breaker for independent modules. */
static efw_status_t module_build_execution_order(void)
{
    g_module_order_n = 0u;
    for (size_t i = 0; i < EFW_MAX_MODULES; ++i) {
        g_module_order[i] = 0u;
        g_module_order_used[i] = 0u;
    }

    while (g_module_order_n < g_module_n) {
        bool selected = false;
        for (size_t candidate = 0; candidate < g_module_n; ++candidate) {
            bool ready = true;
            if (g_module_order_used[candidate]) continue;
            for (size_t dependency = 0; dependency < g_module_n; ++dependency) {
                if (module_has_dependency(candidate, dependency) &&
                    !g_module_order_used[dependency]) {
                    ready = false;
                    break;
                }
            }
            if (!ready) continue;
            g_module_order[g_module_order_n++] = candidate;
            g_module_order_used[candidate] = 1u;
            selected = true;
            break;
        }
        if (!selected) {
            g_module_order_n = 0u;
            return EFW_ERR_INVALID;
        }
    }
    return EFW_OK;
}

/* A blocked prerequisite is not a callback failure: leave the dependent in its
 * current phase so a later init/start can retry once the provider is ready. */
static efw_status_t module_require_dependencies(size_t index, bool starting)
{
    for (size_t dependency = 0; dependency < g_module_n; ++dependency) {
        efw_module_lifecycle_state_t state;
        if (!module_has_dependency(index, dependency)) continue;
        state = g_module_states[dependency];
        if (state != EFW_MODULE_STATE_STARTED &&
            (starting || state != EFW_MODULE_STATE_INITIALIZED)) {
            return EFW_ERR_NOT_READY;
        }
    }
    return EFW_OK;
}

#if EFW_ENABLE_SCHEDULER
static efw_status_t module_scheduler_sync_order(void)
{
    efw_scheduler_handle_t handles[EFW_MAX_MODULES];
    size_t count = 0u;
    efw_status_t s = module_build_execution_order();
    if (s != EFW_OK) return s;
    for (size_t i = 0; i < g_module_order_n; ++i) {
        efw_scheduler_handle_t handle;
        s = module_find_scheduler_binding(g_modules[g_module_order[i]], &handle);
        if (s == EFW_ERR_NOT_FOUND) continue;
        if (s != EFW_OK) return s;
        handles[count++] = handle;
    }
    /* Compute once on the control plane, never query the graph in a timer ISR. */
    return count ? efw_scheduler_order_tasks(handles, count) : EFW_OK;
}
#endif

static efw_status_t module_init_at(size_t index)
{
    efw_module_lifecycle_state_t state = g_module_states[index];
    if (state == EFW_MODULE_STATE_INITIALIZED || state == EFW_MODULE_STATE_STARTED) {
        return EFW_OK;
    }
    if (state == EFW_MODULE_STATE_STOPPED) return EFW_ERR_INVALID_STATE;

    efw_status_t s = module_require_dependencies(index, false);
    if (s != EFW_OK) return s;
    s = module_call(g_modules[index], g_modules[index]->init);
    module_report_fault(g_modules[index], "init", s);
    if (s == EFW_OK) g_module_states[index] = EFW_MODULE_STATE_INITIALIZED;
    return s;
}

static efw_status_t module_start_at(size_t index)
{
    efw_module_lifecycle_state_t state = g_module_states[index];
    if (state == EFW_MODULE_STATE_STARTED) return EFW_OK;
    if (state == EFW_MODULE_STATE_STOPPED) return EFW_ERR_INVALID_STATE;
    if (state == EFW_MODULE_STATE_REGISTERED) return EFW_ERR_NOT_READY;

    efw_status_t s = module_require_dependencies(index, true);
    if (s != EFW_OK) return s;
#if EFW_ENABLE_SCHEDULER
    if (g_modules[index]->config.period_ms != 0u) {
        efw_scheduler_handle_t handle;
        s = module_find_scheduler_binding(g_modules[index], &handle);
        if (s == EFW_ERR_NOT_FOUND) {
            s = module_register_scheduler_task(g_modules[index], 0, &handle);
        }
        if (s != EFW_OK) {
            module_report_fault(g_modules[index], "scheduler.register", s);
            return s;
        }
    }
#endif
    s = module_call(g_modules[index], g_modules[index]->start);
    if (s != EFW_OK) {
        module_report_fault(g_modules[index], "start", s);
        return s;
    }
#if EFW_ENABLE_SCHEDULER
    s = module_scheduler_set_active(g_modules[index], true);
    if (s != EFW_OK) {
        (void)module_call(g_modules[index], g_modules[index]->stop);
        module_report_fault(g_modules[index], "scheduler.activate", s);
        return s;
    }
#endif
    g_module_states[index] = EFW_MODULE_STATE_STARTED;
    return s;
}

static efw_status_t module_poll_at(size_t index,
                                   bool scheduler_owner,
                                   bool execution_owner)
{
    efw_status_t s;

    if (g_module_states[index] == EFW_MODULE_STATE_STOPPED) {
        return EFW_ERR_INVALID_STATE;
    }
    if (g_module_states[index] != EFW_MODULE_STATE_STARTED) return EFW_ERR_NOT_READY;

#if EFW_ENABLE_SCHEDULER
    if (!scheduler_owner) {
        efw_scheduler_handle_t handle;
        s = module_find_scheduler_binding(g_modules[index], &handle);
        if (s == EFW_OK) return EFW_ERR_BUSY;
        if (s != EFW_ERR_NOT_FOUND) return s;
    }
#else
    EFW_UNUSED(scheduler_owner);
#endif

    if (!execution_owner) {
        s = module_execution_begin(true);
        if (s != EFW_OK) return s;
    }

    s = module_call(g_modules[index], g_modules[index]->poll);
    module_report_fault(g_modules[index], "poll", s);
    return execution_owner ? s : module_execution_end(true, s);
}

static efw_status_t module_stop_at(size_t index)
{
    efw_module_lifecycle_state_t state = g_module_states[index];
    if (state == EFW_MODULE_STATE_REGISTERED || state == EFW_MODULE_STATE_STOPPED) {
        return EFW_OK;
    }

    efw_status_t s;
#if EFW_ENABLE_SCHEDULER
    bool scheduler_paused = false;
    bool scheduler_was_active = false;
    efw_scheduler_handle_t scheduler_handle = 0u;
    const efw_scheduler_slot_t *scheduler_slot = 0;
    efw_status_t scheduler_binding_status;
    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_SAFE_STOP) {
        scheduler_binding_status = module_find_scheduler_binding(g_modules[index],
                                                                  &scheduler_handle);
        if (scheduler_binding_status != EFW_OK &&
            scheduler_binding_status != EFW_ERR_NOT_FOUND) {
            module_report_fault(g_modules[index], "scheduler.lookup", scheduler_binding_status);
            return scheduler_binding_status;
        }
        if (scheduler_binding_status == EFW_OK) {
            scheduler_binding_status = efw_scheduler_get_by_handle(scheduler_handle,
                                                                    &scheduler_slot);
            if (scheduler_binding_status != EFW_OK) {
                module_report_fault(g_modules[index], "scheduler.lookup", scheduler_binding_status);
                return scheduler_binding_status;
            }
            scheduler_was_active = scheduler_slot->active != 0u;
        }
        s = module_scheduler_set_active(g_modules[index], false);
        if (s != EFW_OK) {
            module_report_fault(g_modules[index], "scheduler.pause", s);
            return s;
        }
        scheduler_paused = true;
    }
#endif
    s = module_call(g_modules[index], g_modules[index]->stop);
#if EFW_ENABLE_SCHEDULER
    if (s != EFW_OK && scheduler_paused && scheduler_was_active) {
        (void)module_scheduler_set_active(g_modules[index], true);
    }
#endif
    module_report_fault(g_modules[index], "stop", s);
    if (s == EFW_OK) g_module_states[index] = EFW_MODULE_STATE_STOPPED;
    return s;
}

#if EFW_ENABLE_SCHEDULER
static efw_status_t module_scheduler_poll(void *ctx)
{
    const efw_module_ops_t *ops = (const efw_module_ops_t *)ctx;
    size_t index;
    efw_status_t s = module_index_for_ops(ops, &index);
    return s == EFW_OK ? module_poll_at(index, true, false) : s;
}

static efw_status_t module_find_scheduler_binding(const efw_module_ops_t *module,
                                                   efw_scheduler_handle_t *out_handle)
{
    const efw_scheduler_slot_t *slot;
    size_t module_index;
    efw_scheduler_handle_t handle;
    efw_status_t s;
    if (!module || !out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = module_index_for_ops(module, &module_index);
    if (s != EFW_OK) return s;
    handle = g_module_scheduler_handles[module_index];
    if (handle == 0u) {
        module_scheduler_task_clear(module_index);
        return EFW_ERR_NOT_FOUND;
    }
    s = efw_scheduler_get_by_handle(handle, &slot);
    if (s != EFW_OK) {
        if (s == EFW_ERR_INVALID_HANDLE) {
            g_module_scheduler_handles[module_index] = 0u;
            module_scheduler_task_clear(module_index);
        }
        return EFW_ERR_NOT_FOUND;
    }
    if (slot->def.fn != module_scheduler_poll || slot->def.ctx != (void *)module) {
        g_module_scheduler_handles[module_index] = 0u;
        module_scheduler_task_clear(module_index);
        return EFW_ERR_NOT_FOUND;
    }
    *out_handle = handle;
    return EFW_OK;
}

static efw_status_t module_scheduler_set_active(const efw_module_ops_t *module,
                                                bool active)
{
    efw_scheduler_handle_t handle;
    efw_status_t s;
    if (!module) return EFW_ERR_INVALID;
    s = module_find_scheduler_binding(module, &handle);
    if (s == EFW_ERR_NOT_FOUND) return EFW_OK;
    if (s != EFW_OK) return s;
    if (!active && efw_lifecycle_get_state() == EFW_LIFECYCLE_SAFE_STOP) {
        return EFW_OK;
    }
    return active ? efw_scheduler_resume_handle(handle)
                  : efw_scheduler_pause_handle(handle);
}
#endif

static void insert_module_sorted(const efw_module_ops_t *ops) {
    /* 插入排序保持 priority 非递减；相同优先级保持注册先后顺序。 */
    size_t pos = g_module_n;
    for (size_t i = 0; i < g_module_n; ++i) {
        if (g_modules[i]->priority > ops->priority) {
            pos = i;
            break;
        }
    }
    for (size_t i = g_module_n; i > pos; --i) {
        g_modules[i] = g_modules[i - 1];
        g_module_states[i] = g_module_states[i - 1];
#if EFW_ENABLE_SCHEDULER
        g_module_scheduler_handles[i] = g_module_scheduler_handles[i - 1];
        g_module_scheduler_tasks[i] = g_module_scheduler_tasks[i - 1];
#endif
    }
    g_modules[pos] = ops;
    g_module_states[pos] = EFW_MODULE_STATE_REGISTERED;
#if EFW_ENABLE_SCHEDULER
    g_module_scheduler_handles[pos] = 0u;
    module_scheduler_task_clear(pos);
#endif
    g_module_n++;
}

/* ====== 初始化 + 注册 ====== */

efw_status_t efw_module_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_registry_require_task_context();
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = module_registry_require_resettable();
    if (s != EFW_OK) return module_execution_end(false, s);
    g_modules = g_module_default_pool; g_module_cap = EFW_MAX_MODULES; g_module_n = 0;
    atomic_store_explicit(&g_module_poll_dispatching, 0u, memory_order_release);
    atomic_store_explicit(&g_module_enumerating, 0u, memory_order_release);
    g_module_fault_policy = (efw_platform_fault_policy_t){ 0 };
    for (size_t i = 0; i < EFW_MAX_MODULES; ++i) {
        g_module_states[i] = EFW_MODULE_STATE_REGISTERED;
#if EFW_ENABLE_SCHEDULER
        g_module_scheduler_handles[i] = 0u;
        module_scheduler_task_clear(i);
#endif
    }
    s = efw_handle_registry_init(&g_module_handles, g_module_handle_slots,
                                 EFW_MAX_MODULES, EFW_HANDLE_TAG_MODULE);
    return module_execution_end(false, s);
}
efw_status_t efw_module_registry_init_pool(const efw_module_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_registry_require_task_context();
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) return EFW_ERR_INVALID;
    if (capacity > EFW_MAX_MODULES) return EFW_ERR_RANGE;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = module_registry_require_resettable();
    if (s != EFW_OK) return module_execution_end(false, s);
    g_modules = pool;
    g_module_cap = capacity;
    g_module_n = 0;
    atomic_store_explicit(&g_module_poll_dispatching, 0u, memory_order_release);
    atomic_store_explicit(&g_module_enumerating, 0u, memory_order_release);
    g_module_fault_policy = (efw_platform_fault_policy_t){ 0 };
    for (size_t i = 0; i < EFW_MAX_MODULES; ++i) {
        g_module_states[i] = EFW_MODULE_STATE_REGISTERED;
#if EFW_ENABLE_SCHEDULER
        g_module_scheduler_handles[i] = 0u;
        module_scheduler_task_clear(i);
#endif
    }
    s = efw_handle_registry_init(&g_module_handles, g_module_handle_slots,
                                 EFW_MAX_MODULES, EFW_HANDLE_TAG_MODULE);
    return module_execution_end(false, s);
}

efw_status_t efw_module_set_fault_policy(const efw_platform_fault_policy_t *policy)
{
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_registry_require_task_context();
    if (s != EFW_OK) return s;
    if (policy && policy->enabled > 1u) return EFW_ERR_RANGE;
    if (policy && policy->enabled != 0u &&
        (uint32_t)policy->action > (uint32_t)EFW_PLATFORM_FAULT_REQUEST_RESET) {
        return EFW_ERR_RANGE;
    }
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    g_module_fault_policy = policy ? *policy : (efw_platform_fault_policy_t){ 0 };
    return module_execution_end(false, EFW_OK);
}

efw_status_t efw_module_register(const efw_module_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_execution_begin(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ops || !efw_name_valid(ops->name) ||
        (uint32_t)ops->type > (uint32_t)EFW_MODULE_CUSTOM) {
        return module_execution_end(false, EFW_ERR_INVALID);
    }
    for (size_t i = 0; i < g_module_n; ++i)
        if (efw_name_eq(g_modules[i]->name, ops->name))
            return module_execution_end(false, EFW_ERR_ALREADY_EXISTS);
    if (g_module_n >= g_module_cap) return module_execution_end(false, EFW_ERR_FULL);
    efw_status_t handle_status = efw_handle_registry_attach(&g_module_handles, ops);
    if (handle_status != EFW_OK) return module_execution_end(false, handle_status);
    insert_module_sorted(ops);
    return module_execution_end(false, EFW_OK);
}

efw_status_t efw_module_add_dependency(const char *dependent_name,
                                       const char *dependency_name)
{
    const efw_module_ops_t *dependent;
    const efw_module_ops_t *dependency;
    size_t dependent_index;
    size_t dependency_index;
    efw_status_t s;

    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_registry_require_task_context();
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    if (!efw_name_valid(dependent_name) || !efw_name_valid(dependency_name) ||
        efw_name_eq(dependent_name, dependency_name)) {
        return module_execution_end(false, EFW_ERR_INVALID);
    }
    s = efw_module_get(dependent_name, &dependent);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = efw_module_get(dependency_name, &dependency);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(dependent, &dependent_index);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(dependency, &dependency_index);
    if (s != EFW_OK) return module_execution_end(false, s);
    if (g_module_states[dependent_index] != EFW_MODULE_STATE_REGISTERED ||
        g_module_states[dependency_index] != EFW_MODULE_STATE_REGISTERED) {
        return module_execution_end(false, EFW_ERR_INVALID_STATE);
    }

    s = efw_dependency_add(EFW_DEPENDENCY_MODULE, dependent_name,
                           EFW_DEPENDENCY_MODULE, dependency_name);
    if (s != EFW_OK) return module_execution_end(false, s);
#if EFW_ENABLE_SCHEDULER
    s = module_scheduler_sync_order();
#else
    s = module_build_execution_order();
#endif
    if (s != EFW_OK) {
        (void)efw_dependency_remove(EFW_DEPENDENCY_MODULE, dependent_name,
                                     EFW_DEPENDENCY_MODULE, dependency_name);
        return module_execution_end(false, s);
    }
    return module_execution_end(false, EFW_OK);
}

efw_status_t efw_module_remove_dependency(const char *dependent_name,
                                          const char *dependency_name)
{
    const efw_module_ops_t *dependent;
    const efw_module_ops_t *dependency;
    efw_status_t s;

    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_registry_require_task_context();
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    if (!efw_name_valid(dependent_name) || !efw_name_valid(dependency_name)) {
        return module_execution_end(false, EFW_ERR_INVALID);
    }
    s = efw_module_get(dependent_name, &dependent);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = efw_module_get(dependency_name, &dependency);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = efw_dependency_remove(EFW_DEPENDENCY_MODULE, dependent->name,
                              EFW_DEPENDENCY_MODULE, dependency->name);
#if EFW_ENABLE_SCHEDULER
    if (s == EFW_OK) {
        s = module_scheduler_sync_order();
        if (s != EFW_OK) {
            (void)efw_dependency_add(EFW_DEPENDENCY_MODULE, dependent->name,
                                     EFW_DEPENDENCY_MODULE, dependency->name);
        }
    }
#endif
    return module_execution_end(false, s);
}

efw_status_t efw_module_get(const char *name, const efw_module_ops_t **out_ops) {
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (module_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (module_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_module_n; ++i)
        if (efw_name_eq(g_modules[i]->name, name)) {
            *out_ops = g_modules[i];
            return EFW_OK;
        }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_module_get_handle(const char *name, efw_module_handle_t *out_handle) {
    const efw_module_ops_t *ops;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    if (module_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_module_get(name, &ops);
    if (s != EFW_OK) return s;
    return efw_handle_registry_get(&g_module_handles, ops, out_handle);
}

efw_status_t efw_module_get_by_handle(efw_module_handle_t handle,
                                      const efw_module_ops_t **out_ops) {
    const void *object;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (module_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    s = efw_handle_registry_resolve(&g_module_handles, handle, &object);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_module_ops_t *)object;
    return EFW_OK;
}

efw_status_t efw_module_get_state(const char *name,
                                  efw_module_lifecycle_state_t *out_state)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s;
    if (!out_state) return EFW_ERR_INVALID;
    *out_state = EFW_MODULE_STATE_REGISTERED;
    if (module_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    s = efw_module_get(name, &ops);
    if (s != EFW_OK) return s;
    s = module_index_for_ops(ops, &index);
    if (s != EFW_OK) return s;
    *out_state = g_module_states[index];
    return EFW_OK;
}

efw_status_t efw_module_get_state_handle(efw_module_handle_t handle,
                                         efw_module_lifecycle_state_t *out_state)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s;
    if (!out_state) return EFW_ERR_INVALID;
    *out_state = EFW_MODULE_STATE_REGISTERED;
    if (module_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    s = efw_module_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    s = module_index_for_ops(ops, &index);
    if (s != EFW_OK) return s;
    *out_state = g_module_states[index];
    return EFW_OK;
}

efw_status_t efw_module_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_execution_begin(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) {
        return module_execution_end(false, EFW_ERR_INVALID);
    }
    for (size_t i = 0; i < g_module_n; ++i) {
        if (efw_name_eq(g_modules[i]->name, name)) {
            if (efw_dependency_has_dependents(EFW_DEPENDENCY_MODULE, name)) {
                return module_execution_end(false, EFW_ERR_BUSY);
            }
            (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_MODULE, name);
            (void)efw_handle_registry_detach(&g_module_handles, g_modules[i]);
            for (size_t j = i; j < g_module_n - 1; ++j) {
                g_modules[j] = g_modules[j + 1];
                g_module_states[j] = g_module_states[j + 1];
#if EFW_ENABLE_SCHEDULER
                g_module_scheduler_handles[j] = g_module_scheduler_handles[j + 1];
                g_module_scheduler_tasks[j] = g_module_scheduler_tasks[j + 1];
#endif
            }
            g_module_n--;
            g_module_states[g_module_n] = EFW_MODULE_STATE_REGISTERED;
#if EFW_ENABLE_SCHEDULER
            g_module_scheduler_handles[g_module_n] = 0u;
            module_scheduler_task_clear(g_module_n);
#endif
            return module_execution_end(false, EFW_OK);
        }
    }
    return module_execution_end(false, EFW_ERR_NOT_FOUND);
}

size_t efw_module_count(void) {
    return module_registry_require_task_context() == EFW_OK &&
           module_registry_require_current() == EFW_OK ? g_module_n : 0u;
}

void efw_module_enumerate(efw_module_enumerate_fn fn, void *user) {
    uint8_t expected = 0u;
    efw_status_t status;
    if (!fn || module_registry_require_task_context() != EFW_OK ||
        module_registry_require_current() != EFW_OK) return;
    status = module_execution_begin(false);
    if (status != EFW_OK) return;
    if (!atomic_compare_exchange_strong_explicit(
            &g_module_enumerating, &expected, 1u,
            memory_order_acq_rel, memory_order_acquire)) {
        (void)module_execution_end(false, EFW_ERR_BUSY);
        return;
    }
    for (size_t i = 0; i < g_module_n; ++i) {
        fn(g_modules[i], user);
    }
    atomic_store_explicit(&g_module_enumerating, 0u, memory_order_release);
    (void)module_execution_end(false, EFW_OK);
}

/* ====== 单模块操作 ====== */

efw_status_t efw_module_init(const char *name)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(false);
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = efw_module_get(name, &ops);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(ops, &index);
    if (s == EFW_OK) s = module_init_at(index);
    return module_execution_end(false, s);
}

efw_status_t efw_module_init_handle(efw_module_handle_t handle)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(false);
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = efw_module_get_by_handle(handle, &ops);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(ops, &index);
    if (s == EFW_OK) s = module_init_at(index);
    return module_execution_end(false, s);
}

efw_status_t efw_module_start(const char *name)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(false);
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = efw_module_get(name, &ops);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(ops, &index);
    if (s == EFW_OK) s = module_start_at(index);
    return module_execution_end(false, s);
}

efw_status_t efw_module_start_handle(efw_module_handle_t handle)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(false);
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = efw_module_get_by_handle(handle, &ops);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(ops, &index);
    if (s == EFW_OK) s = module_start_at(index);
    return module_execution_end(false, s);
}

efw_status_t efw_module_stop(const char *name)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(true);
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = efw_module_get(name, &ops);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(ops, &index);
    if (s == EFW_OK) s = module_stop_at(index);
    return module_execution_end(false, s);
}

efw_status_t efw_module_stop_handle(efw_module_handle_t handle)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(true);
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = efw_module_get_by_handle(handle, &ops);
    if (s != EFW_OK) return module_execution_end(false, s);
    s = module_index_for_ops(ops, &index);
    if (s == EFW_OK) s = module_stop_at(index);
    return module_execution_end(false, s);
}

efw_status_t efw_module_poll(const char *name)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(false);
    if (s != EFW_OK) return s;
    s = efw_module_get(name, &ops);
    if (s != EFW_OK) return s;
    s = module_index_for_ops(ops, &index);
    return s == EFW_OK ? module_poll_at(index, false, false) : s;
}

efw_status_t efw_module_poll_handle(efw_module_handle_t handle)
{
    const efw_module_ops_t *ops;
    size_t index;
    efw_status_t s = module_require_runtime(false);
    if (s != EFW_OK) return s;
    s = efw_module_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    s = module_index_for_ops(ops, &index);
    return s == EFW_OK ? module_poll_at(index, false, false) : s;
}

/* ====== 批量操作（稳定拓扑序，priority 作为独立节点的 tie-breaker） ====== */

efw_status_t efw_module_init_all(void) {
    efw_status_t lifecycle_status = module_require_runtime(false);
    efw_status_t first_err = EFW_OK;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_execution_begin(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_build_execution_order();
    if (lifecycle_status != EFW_OK) {
        return module_execution_end(false, lifecycle_status);
    }
    for (size_t order_index = 0; order_index < g_module_order_n; ++order_index) {
        size_t i = g_module_order[order_index];
        efw_status_t s = module_init_at(i);
        if (s != EFW_OK && first_err == EFW_OK) {
            first_err = s;
            efw_diag_set(s, "module", g_modules[i]->name, "init failed");
        }
    }
    return module_execution_end(false, first_err);
}

efw_status_t efw_module_start_all(void) {
    efw_status_t lifecycle_status = module_require_runtime(false);
    efw_status_t first_err = EFW_OK;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_execution_begin(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_build_execution_order();
    if (lifecycle_status != EFW_OK) {
        return module_execution_end(false, lifecycle_status);
    }
    for (size_t order_index = 0; order_index < g_module_order_n; ++order_index) {
        size_t i = g_module_order[order_index];
        efw_status_t s = module_start_at(i);
        if (s != EFW_OK && first_err == EFW_OK) {
            first_err = s;
            efw_diag_set(s, "module", g_modules[i]->name, "start failed");
        }
    }
    return module_execution_end(false, first_err);
}

efw_status_t efw_module_poll_all(void) {
    efw_status_t lifecycle_status = module_require_runtime(false);
    efw_status_t first_err = EFW_OK;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_execution_begin(true);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_build_execution_order();
    if (lifecycle_status != EFW_OK) {
        return module_execution_end(true, lifecycle_status);
    }
    for (size_t order_index = 0; order_index < g_module_order_n; ++order_index) {
        size_t i = g_module_order[order_index];
        efw_status_t s;
#if EFW_ENABLE_SCHEDULER
        efw_scheduler_handle_t scheduler_handle;
        s = module_find_scheduler_binding(g_modules[i], &scheduler_handle);
        if (s == EFW_OK) continue;
        if (s != EFW_ERR_NOT_FOUND) {
            if (first_err == EFW_OK) {
                first_err = s;
                efw_diag_set(s, "module", g_modules[i]->name,
                             "scheduler-owned poll lookup failed");
            }
            continue;
        }
#endif
        s = module_poll_at(i, false, true);
        if (s != EFW_OK && first_err == EFW_OK) {
            first_err = s;
            efw_diag_set(s, "module", g_modules[i]->name, "poll failed");
        }
    }
    return module_execution_end(true, first_err);
}

#if EFW_ENABLE_SCHEDULER
static efw_status_t module_register_scheduler_task(
    const efw_module_ops_t *module,
    const efw_module_config_t *schedule,
    efw_scheduler_handle_t *out_handle)
{
    const efw_module_config_t *policy;
    size_t module_index;
    efw_scheduler_task_descriptor_t *task;
    efw_status_t s;

    *out_handle = 0u;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    /* An explicit policy overrides the Module-owned policy. */
    policy = schedule ? schedule : &module->config;
    if (policy->period_ms == 0u) return EFW_ERR_INVALID;

    s = module_index_for_ops(module, &module_index);
    if (s != EFW_OK) return s;
    if (g_module_scheduler_handles[module_index] != 0u) {
        efw_scheduler_handle_t existing_handle;
        s = module_find_scheduler_binding(module, &existing_handle);
        if (s == EFW_OK) return EFW_ERR_ALREADY_EXISTS;
        if (s != EFW_ERR_NOT_FOUND) return s;
    }

    task = &g_module_scheduler_tasks[module_index];
    memset(task, 0, sizeof(*task));
    task->name = module->name;
    task->fn = module_scheduler_poll;
    task->ctx = (void *)module;
    task->config.period_ms = policy->period_ms;
    task->config.deadline_ms = policy->deadline_ms;
    task->config.budget_us = policy->budget_us;
    task->config.criticality = policy->criticality;
    task->config.overrun_policy = policy->overrun_policy;
    task->config.callback_failure_policy = policy->callback_failure_policy;

    s = efw_scheduler_register_descriptor(task);
    if (s != EFW_OK) {
        module_scheduler_task_clear(module_index);
        return s;
    }
    s = efw_scheduler_get_handle(module->name, out_handle);
    if (s != EFW_OK) {
        (void)efw_scheduler_unregister(module->name);
        module_scheduler_task_clear(module_index);
        *out_handle = 0u;
        return s;
    }
    s = efw_dependency_add(EFW_DEPENDENCY_SCHEDULER, module->name,
                           EFW_DEPENDENCY_MODULE, module->name);
    if (s != EFW_OK) {
        (void)efw_scheduler_unregister(module->name);
        module_scheduler_task_clear(module_index);
        *out_handle = 0u;
        return s;
    }
    g_module_scheduler_handles[module_index] = *out_handle;
    s = module_scheduler_set_active(module,
                                    g_module_states[module_index] == EFW_MODULE_STATE_STARTED);
    if (s == EFW_OK) s = module_scheduler_sync_order();
    if (s != EFW_OK) {
        (void)efw_dependency_remove(EFW_DEPENDENCY_SCHEDULER,
                                     module->name,
                                     EFW_DEPENDENCY_MODULE,
                                     module->name);
        (void)efw_scheduler_unregister(module->name);
        module_scheduler_task_clear(module_index);
        g_module_scheduler_handles[module_index] = 0u;
        *out_handle = 0u;
        return s;
    }
    return EFW_OK;
}

efw_status_t efw_module_register_scheduler_task(const char *name,
                                                 const efw_module_config_t *schedule,
                                                 efw_scheduler_handle_t *out_handle)
{
    const efw_module_ops_t *module;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    s = efw_module_get(name, &module);
    if (s == EFW_OK) s = module_register_scheduler_task(module, schedule, out_handle);
    return module_execution_end(false, s);
}

efw_status_t efw_module_get_scheduler_task_handle(const char *name,
                                                  efw_scheduler_handle_t *out_handle)
{
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    {
        const efw_module_ops_t *module;
        efw_scheduler_handle_t handle;
        s = efw_module_get(name, &module);
        if (s != EFW_OK) return module_execution_end(false, s);
        s = module_find_scheduler_binding(module, &handle);
        if (s == EFW_OK) *out_handle = handle;
    }
    return module_execution_end(false, s);
}

efw_status_t efw_module_unregister_scheduler_task(const char *name)
{
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = module_execution_begin(false);
    if (s != EFW_OK) return s;
    {
        const efw_module_ops_t *module;
        efw_scheduler_handle_t handle;
        size_t module_index;
        s = efw_module_get(name, &module);
        if (s != EFW_OK) return module_execution_end(false, s);
        s = module_find_scheduler_binding(module, &handle);
        if (s == EFW_OK) {
            s = module_index_for_ops(module, &module_index);
            if (s != EFW_OK) return module_execution_end(false, s);
        }
        if (s != EFW_OK) return module_execution_end(false, s);
        s = efw_scheduler_unregister(module->name);
        if (s == EFW_OK) {
            g_module_scheduler_handles[module_index] = 0u;
            module_scheduler_task_clear(module_index);
        }
        return module_execution_end(false, s);
    }
}
#endif

efw_status_t efw_module_stop_all(void) {
    efw_status_t lifecycle_status = module_require_runtime(true);
    efw_status_t first_err = EFW_OK;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = module_execution_begin(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;

    lifecycle_status = module_build_execution_order();
    if (lifecycle_status != EFW_OK) {
        return module_execution_end(false, lifecycle_status);
    }

    /* Stop in reverse dependency order so dependents release before providers. */
    for (size_t order_index = g_module_order_n; order_index > 0u; --order_index) {
        size_t i = g_module_order[order_index - 1u];
        const efw_module_ops_t *ops = g_modules[i];
        efw_status_t s = module_stop_at(i);
        if (s != EFW_OK && first_err == EFW_OK) {
            first_err = s;
            efw_diag_set(s, "module", ops->name, "stop failed");
        }
    }
    return module_execution_end(false, first_err);
}

size_t efw_module_count_by_type(efw_module_type_t type) {
    size_t n = 0;
    if (module_registry_require_task_context() != EFW_OK ||
        module_registry_require_current() != EFW_OK) return 0u;
    for (size_t i = 0; i < g_module_n; ++i)
        if (g_modules[i]->type == type) ++n;
    return n;
}

#endif
