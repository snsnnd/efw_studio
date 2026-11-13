/**
 * @file    actuator_registry.c
 * @brief   Actuator (执行器设备层) 注册表实现
 *
 * 本文件由 EFW_ENABLE_ACTUATOR 宏控制编译。
 *
 * =========================================================================
 * Actuator vs Sensor (对称设计)
 * =========================================================================
 *
 *   Sensor   感知 (read)  — 从物理世界获取数据
 *   Actuator 执行 (write) — 向物理世界施加控制
 *
 *   两者结构高度对称：都有 init、绑定 HAL/COMM、注册时校验。
 *   区别：Actuator 多了 enable/disable 操作。
 *
 * =========================================================================
 * 为什么需要 enable/disable？
 * =========================================================================
 *
 *   "输出为 0" ≠ "完全关闭"：
 *     - 电机 speed=0 ≠ 驱动器断电 (断电后电机可自由转动)
 *     - 舵机 angle=0° ≠ 舵机断电 (断电后释放力矩)
 *
 *   分离 enable/disable 与 write 使安全逻辑清晰：
 *     启动：enable → write(初值)
 *     运行：write... write...
 *     急停：disable (跳过 write，直接断电)
 *     关闭：write(安全值) → disable
 */

#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "efw/core/registry.h"
#include "efw/device/actuator.h"
#include "efw/platform/platform.h"
#include <stdatomic.h>

#if EFW_ENABLE_ACTUATOR

static const efw_actuator_ops_t *g_actuator_default_pool[EFW_MAX_ACTUATORS];
static const efw_actuator_ops_t **g_actuators = g_actuator_default_pool;
static size_t g_actuator_cap = EFW_MAX_ACTUATORS;
static size_t g_actuator_n;
static efw_handle_slot_t g_actuator_handle_slots[EFW_MAX_ACTUATORS];
static efw_handle_registry_t g_actuator_handles;
static _Atomic(uint8_t) g_actuator_enumerating;

static efw_status_t actuator_registry_require_task_context(void)
{
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    return atomic_load_explicit(&g_actuator_enumerating, memory_order_acquire) != 0u
        ? EFW_ERR_BUSY : EFW_OK;
}

static efw_status_t actuator_registry_require_current(void)
{
    return efw_handle_registry_is_current(&g_actuator_handles)
        ? EFW_OK : EFW_ERR_NOT_READY;
}

static efw_status_t actuator_require_command(bool allow_safe_stop)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (actuator_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (state == EFW_LIFECYCLE_SAFE_STOP && !allow_safe_stop) {
        return EFW_ERR_INVALID_STATE;
    }
    return EFW_OK;
}

static efw_status_t actuator_registry_require_resettable(void)
{
    if (efw_handle_registry_is_current(&g_actuator_handles) && g_actuator_n != 0u) {
        return EFW_ERR_BUSY;
    }
    return EFW_OK;
}

/* 执行器表保存“如何写出控制量”的对象，不保存具体命令或运行状态。 */
efw_status_t efw_actuator_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = actuator_registry_require_task_context();
    if (s != EFW_OK) return s;
    s = actuator_registry_require_resettable();
    if (s != EFW_OK) return s;
    g_actuators = g_actuator_default_pool; g_actuator_cap = EFW_MAX_ACTUATORS; g_actuator_n = 0;
    atomic_store_explicit(&g_actuator_enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&g_actuator_handles, g_actuator_handle_slots,
                                    EFW_MAX_ACTUATORS, EFW_HANDLE_TAG_ACTUATOR);
}
efw_status_t efw_actuator_registry_init_pool(const efw_actuator_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = actuator_registry_require_task_context();
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "actuator", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_ACTUATORS) return EFW_ERR_RANGE;
    s = actuator_registry_require_resettable();
    if (s != EFW_OK) return s;
    g_actuators = pool; g_actuator_cap = capacity; g_actuator_n = 0;
    atomic_store_explicit(&g_actuator_enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&g_actuator_handles, g_actuator_handle_slots,
                                    EFW_MAX_ACTUATORS, EFW_HANDLE_TAG_ACTUATOR);
}

efw_status_t efw_actuator_register(const efw_actuator_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = actuator_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = actuator_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ops || !efw_name_valid(ops->name) || !ops->write ||
        (uint32_t)ops->type > (uint32_t)EFW_ACTUATOR_CUSTOM) {
        efw_diag_set(EFW_ERR_INVALID, "actuator", 0, "invalid ops");
        return EFW_ERR_INVALID;
    }
    /* 和传感器一样，跨层名称引用在注册时完成校验。 */
    if (ops->hal_name) {
#if EFW_ENABLE_HAL
        const efw_hal_ops_t *hal;
        efw_status_t s = efw_hal_get(ops->hal_name, &hal);
        if (s != EFW_OK) return s;
#else
        return EFW_ERR_INVALID;
#endif
    }
    if (ops->comm_name) {
#if EFW_ENABLE_COMM
        const efw_comm_ops_t *comm;
        efw_status_t s = efw_comm_get(ops->comm_name, &comm);
        if (s != EFW_OK) return s;
#else
        return EFW_ERR_INVALID;
#endif
    }
    for (size_t i = 0; i < g_actuator_n; ++i)
        if (efw_name_eq(g_actuators[i]->name, ops->name))
            { efw_diag_set(EFW_ERR_ALREADY_EXISTS, "actuator", ops->name, "duplicate name"); return EFW_ERR_ALREADY_EXISTS; }
    if (g_actuator_n >= g_actuator_cap) { efw_diag_set(EFW_ERR_FULL, "actuator", ops->name, "pool full"); return EFW_ERR_FULL; }
    efw_status_t handle_status = efw_handle_registry_attach(&g_actuator_handles, ops);
    if (handle_status != EFW_OK) return handle_status;
    if (ops->hal_name) {
        efw_status_t dependency_status = efw_dependency_add(
            EFW_DEPENDENCY_ACTUATOR, ops->name, EFW_DEPENDENCY_HAL, ops->hal_name);
        if (dependency_status != EFW_OK) {
            (void)efw_handle_registry_detach(&g_actuator_handles, ops);
            return dependency_status;
        }
    }
    if (ops->comm_name) {
        efw_status_t dependency_status = efw_dependency_add(
            EFW_DEPENDENCY_ACTUATOR, ops->name, EFW_DEPENDENCY_COMM, ops->comm_name);
        if (dependency_status != EFW_OK) {
            if (ops->hal_name) {
                (void)efw_dependency_remove(EFW_DEPENDENCY_ACTUATOR, ops->name,
                                             EFW_DEPENDENCY_HAL, ops->hal_name);
            }
            (void)efw_handle_registry_detach(&g_actuator_handles, ops);
            return dependency_status;
        }
    }
    g_actuators[g_actuator_n++] = ops;
    return EFW_OK;
}

efw_status_t efw_actuator_get(const char *name, const efw_actuator_ops_t **out_ops) {
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (actuator_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (actuator_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_actuator_n; ++i)
        if (efw_name_eq(g_actuators[i]->name, name)) {
            *out_ops = g_actuators[i];
            return EFW_OK;
        }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_actuator_get_handle(const char *name, efw_actuator_handle_t *out_handle) {
    const efw_actuator_ops_t *ops;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    if (actuator_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (actuator_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_actuator_get(name, &ops);
    if (s != EFW_OK) return s;
    return efw_handle_registry_get(&g_actuator_handles, ops, out_handle);
}

efw_status_t efw_actuator_get_by_handle(efw_actuator_handle_t handle,
                                        const efw_actuator_ops_t **out_ops) {
    const void *object;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (actuator_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    s = efw_handle_registry_resolve(&g_actuator_handles, handle, &object);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_actuator_ops_t *)object;
    return EFW_OK;
}

efw_status_t efw_actuator_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = actuator_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = actuator_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_actuator_n; ++i) {
        if (efw_name_eq(g_actuators[i]->name, name)) {
            if (efw_dependency_has_dependents(EFW_DEPENDENCY_ACTUATOR, name)) {
                return EFW_ERR_BUSY;
            }
            (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_ACTUATOR, name);
            (void)efw_handle_registry_detach(&g_actuator_handles, g_actuators[i]);
            g_actuators[i] = g_actuators[--g_actuator_n];
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

size_t efw_actuator_count(void) {
    return actuator_registry_require_task_context() == EFW_OK &&
           actuator_registry_require_current() == EFW_OK ? g_actuator_n : 0u;
}

size_t efw_actuator_count_by_type(efw_actuator_type_t type) {
    size_t n = 0;
    if (actuator_registry_require_task_context() != EFW_OK ||
        actuator_registry_require_current() != EFW_OK) return 0u;
    for (size_t i = 0; i < g_actuator_n; ++i)
        if (g_actuators[i]->type == type) ++n;
    return n;
}

void efw_actuator_enumerate(efw_actuator_enumerate_fn fn, void *user) {
    uint8_t expected = 0u;
    if (!fn || actuator_registry_require_task_context() != EFW_OK ||
        actuator_registry_require_current() != EFW_OK) return;
    if (!atomic_compare_exchange_strong_explicit(
            &g_actuator_enumerating, &expected, 1u,
            memory_order_acq_rel, memory_order_acquire)) return;
    for (size_t i = 0; i < g_actuator_n; ++i) {
        fn(g_actuators[i], user);
    }
    atomic_store_explicit(&g_actuator_enumerating, 0u, memory_order_release);
}

/* ====== IO 绑定查询 ====== */

efw_status_t efw_actuator_bind_hal(const char *actuator_name, const efw_hal_ops_t **out_hal) {
#if EFW_ENABLE_HAL
    const efw_actuator_ops_t *actuator;
    efw_status_t s = efw_actuator_get(actuator_name, &actuator);
    if (s != EFW_OK) return s;
    if (!actuator->hal_name) return EFW_ERR_NOT_FOUND;
    return efw_hal_get(actuator->hal_name, out_hal);
#else
    EFW_UNUSED(actuator_name); EFW_UNUSED(out_hal);
    return EFW_ERR_INVALID;
#endif
}

efw_status_t efw_actuator_bind_hal_handle(efw_actuator_handle_t actuator_handle,
                                           efw_hal_handle_t *out_hal_handle) {
#if EFW_ENABLE_HAL
    const efw_actuator_ops_t *actuator;
    efw_status_t s;
    if (!out_hal_handle) return EFW_ERR_INVALID;
    *out_hal_handle = 0u;
    s = efw_actuator_get_by_handle(actuator_handle, &actuator);
    if (s != EFW_OK) return s;
    if (!actuator->hal_name) return EFW_ERR_NOT_FOUND;
    return efw_hal_get_handle(actuator->hal_name, out_hal_handle);
#else
    EFW_UNUSED(actuator_handle); EFW_UNUSED(out_hal_handle);
    return EFW_ERR_INVALID;
#endif
}

efw_status_t efw_actuator_bind_comm(const char *actuator_name, const efw_comm_ops_t **out_comm) {
#if EFW_ENABLE_COMM
    const efw_actuator_ops_t *actuator;
    efw_status_t s = efw_actuator_get(actuator_name, &actuator);
    if (s != EFW_OK) return s;
    if (!actuator->comm_name) return EFW_ERR_NOT_FOUND;
    return efw_comm_get(actuator->comm_name, out_comm);
#else
    EFW_UNUSED(actuator_name); EFW_UNUSED(out_comm);
    return EFW_ERR_INVALID;
#endif
}

efw_status_t efw_actuator_bind_comm_handle(efw_actuator_handle_t actuator_handle,
                                            efw_comm_handle_t *out_comm_handle) {
#if EFW_ENABLE_COMM
    const efw_actuator_ops_t *actuator;
    efw_status_t s;
    if (!out_comm_handle) return EFW_ERR_INVALID;
    *out_comm_handle = 0u;
    s = efw_actuator_get_by_handle(actuator_handle, &actuator);
    if (s != EFW_OK) return s;
    if (!actuator->comm_name) return EFW_ERR_NOT_FOUND;
    return efw_comm_get_handle(actuator->comm_name, out_comm_handle);
#else
    EFW_UNUSED(actuator_handle); EFW_UNUSED(out_comm_handle);
    return EFW_ERR_INVALID;
#endif
}

/* ====== 便捷操作 ====== */

efw_status_t efw_actuator_init_device(const char *name) {  /* init 可空 */
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->init ? ops->init(ops->ctx) : EFW_OK;
}

efw_status_t efw_actuator_init_device_handle(efw_actuator_handle_t handle) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->init ? ops->init(ops->ctx) : EFW_OK;
}

efw_status_t efw_actuator_enable(const char *name) {  /* enable 可空 */
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->enable ? ops->enable(ops->ctx) : EFW_OK;
}

efw_status_t efw_actuator_enable_handle(efw_actuator_handle_t handle) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->enable ? ops->enable(ops->ctx) : EFW_OK;
}

efw_status_t efw_actuator_disable(const char *name) {  /* disable 可空 */
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(true);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->disable ? ops->disable(ops->ctx) : EFW_OK;
}

efw_status_t efw_actuator_disable_handle(efw_actuator_handle_t handle) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(true);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->disable ? ops->disable(ops->ctx) : EFW_OK;
}

/**
 * @brief 写入执行器控制指令 ★ 最常用 API
 * cmd 指向控制结构体 (efw_actuator_cmd_t / efw_motor_cmd_t / 自定义)
 */
efw_status_t efw_actuator_write(const char *name, const void *cmd, uint16_t cmd_size) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get(name, &ops);
    if (s != EFW_OK) return s;
    if (!cmd || cmd_size == 0u) return EFW_ERR_INVALID;       /* cmd 不能为空——必须指定控制值 */
    return ops->write(ops->ctx, cmd, cmd_size);
}

efw_status_t efw_actuator_write_handle(efw_actuator_handle_t handle,
                                       const void *cmd, uint16_t cmd_size) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    if (!cmd || cmd_size == 0u) return EFW_ERR_INVALID;
    return ops->write(ops->ctx, cmd, cmd_size);
}

#endif /* EFW_ENABLE_ACTUATOR */
