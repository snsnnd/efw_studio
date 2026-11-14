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
#include "efw/device/actuator.h"
#include "efw/platform/platform.h"
#include "internal/registry.h"
#include "internal/io_internal.h"
#include <stdatomic.h>

#if EFW_ENABLE_ACTUATOR

static efw_registry_entry_t g_actuator_entries[EFW_MAX_ACTUATORS];
static const efw_actuator_ops_t *g_actuator_default_pool[EFW_MAX_ACTUATORS];
static efw_handle_slot_t g_actuator_handle_slots[EFW_MAX_ACTUATORS];
static _Atomic(uint8_t) g_actuator_enumerating;
static efw_registry_t g_actuator_registry = {
    .entries = g_actuator_entries,
    .pool = (const void **)g_actuator_default_pool,
    .capacity = EFW_MAX_ACTUATORS,
    .handle_slots = g_actuator_handle_slots,
    .handle_capacity = EFW_MAX_ACTUATORS,
    .enumerating = &g_actuator_enumerating,
    .handle_tag = EFW_HANDLE_TAG_ACTUATOR
};

static efw_status_t actuator_require_command(bool allow_safe_stop)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (efw_registry_require_task_context(&g_actuator_registry) != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (state == EFW_LIFECYCLE_SAFE_STOP && !allow_safe_stop) {
        return EFW_ERR_INVALID_STATE;
    }
    return EFW_OK;
}

/* 执行器表保存“如何写出控制量”的对象，不保存具体命令或运行状态。 */
efw_status_t efw_actuator_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_actuator_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_resettable(&g_actuator_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_actuator_registry, g_actuator_entries,
                           (const void **)g_actuator_default_pool, EFW_MAX_ACTUATORS,
                           g_actuator_handle_slots, EFW_MAX_ACTUATORS,
                           &g_actuator_enumerating, EFW_HANDLE_TAG_ACTUATOR);
    return efw_registry_reset(&g_actuator_registry);
}
efw_status_t efw_actuator_registry_init_pool(const efw_actuator_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_actuator_registry);
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "actuator", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_ACTUATORS) return EFW_ERR_RANGE;
    s = efw_registry_require_resettable(&g_actuator_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_actuator_registry, g_actuator_entries,
                           (const void **)pool, capacity,
                           g_actuator_handle_slots, EFW_MAX_ACTUATORS,
                           &g_actuator_enumerating, EFW_HANDLE_TAG_ACTUATOR);
    return efw_registry_reset(&g_actuator_registry);
}

efw_status_t efw_actuator_register(const efw_actuator_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_actuator_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_actuator_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ops || ops->base.kind != EFW_DEVICE_KIND_ACTUATOR ||
        !efw_name_valid(ops->base.name) || !ops->write ||
        (uint32_t)ops->type > (uint32_t)EFW_ACTUATOR_CUSTOM) {
        efw_diag_set(EFW_ERR_INVALID, "actuator", 0, "invalid ops");
        return EFW_ERR_INVALID;
    }
    /* 和传感器一样，IO 绑定在注册时完成校验。 */
    if (ops->base.io != 0u) {
        uint8_t io_tag = (uint8_t)(ops->base.io >> EFW_HANDLE_TAG_SHIFT);
        if (io_tag == EFW_HANDLE_TAG_HAL) {
#if EFW_ENABLE_HAL
            const efw_hal_ops_t *hal;
            efw_status_t s = efw_hal_get_by_handle(
                efw_io_handle_to_hal(ops->base.io), &hal);
            if (s != EFW_OK) return s;
#else
            return EFW_ERR_INVALID;
#endif
        } else if (io_tag == EFW_HANDLE_TAG_COMM) {
#if EFW_ENABLE_COMM
            const efw_comm_ops_t *comm;
            efw_status_t s = efw_comm_get_by_handle(
                efw_io_handle_to_comm(ops->base.io), &comm);
            if (s != EFW_OK) return s;
#else
            return EFW_ERR_INVALID;
#endif
        } else {
            return EFW_ERR_INVALID;
        }
    }
    efw_status_t s = efw_registry_add(&g_actuator_registry, ops->base.name,
                                      (uint32_t)ops->type, ops);
    if (s == EFW_ERR_ALREADY_EXISTS) {
        efw_diag_set(EFW_ERR_ALREADY_EXISTS, "actuator", ops->base.name, "duplicate name");
        return s;
    }
    if (s == EFW_ERR_FULL) {
        efw_diag_set(EFW_ERR_FULL, "actuator", ops->base.name, "pool full");
        return s;
    }
    if (s != EFW_OK) return s;
    if (ops->base.io != 0u) {
        uint8_t io_tag = (uint8_t)(ops->base.io >> EFW_HANDLE_TAG_SHIFT);
        efw_status_t dependency_status = EFW_ERR_INVALID;
        if (io_tag == EFW_HANDLE_TAG_HAL) {
#if EFW_ENABLE_HAL
            const efw_hal_ops_t *hal;
            dependency_status = efw_hal_get_by_handle(
                efw_io_handle_to_hal(ops->base.io), &hal);
            if (dependency_status == EFW_OK) {
                dependency_status = efw_dependency_add(
                    EFW_DEPENDENCY_ACTUATOR, ops->base.name,
                    EFW_DEPENDENCY_HAL, hal->base.name);
            }
#endif
        } else if (io_tag == EFW_HANDLE_TAG_COMM) {
#if EFW_ENABLE_COMM
            const efw_comm_ops_t *comm;
            dependency_status = efw_comm_get_by_handle(
                efw_io_handle_to_comm(ops->base.io), &comm);
            if (dependency_status == EFW_OK) {
                dependency_status = efw_dependency_add(
                    EFW_DEPENDENCY_ACTUATOR, ops->base.name,
                    EFW_DEPENDENCY_COMM, comm->base.name);
            }
#endif
        }
        if (dependency_status != EFW_OK) {
            (void)efw_registry_remove(&g_actuator_registry, ops->base.name);
            return dependency_status;
        }
    }
    return EFW_OK;
}

efw_status_t efw_actuator_get(const char *name, const efw_actuator_ops_t **out_ops) {
    const void *ops;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_find(&g_actuator_registry, name, &ops);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_actuator_ops_t *)ops;
    return EFW_OK;
}

efw_status_t efw_actuator_get_handle(const char *name, efw_actuator_handle_t *out_handle) {
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_registry_require_task_context(&g_actuator_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_current(&g_actuator_registry);
    if (s != EFW_OK) return s;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    return efw_registry_get_handle(&g_actuator_registry, name, out_handle);
}

efw_status_t efw_actuator_get_by_handle(efw_actuator_handle_t handle,
                                        const efw_actuator_ops_t **out_ops) {
    const void *object;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_get_by_handle(&g_actuator_registry, handle, &object);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_actuator_ops_t *)object;
    return EFW_OK;
}

efw_status_t efw_actuator_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_actuator_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_actuator_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    if (efw_dependency_has_dependents(EFW_DEPENDENCY_ACTUATOR, name)) {
        return EFW_ERR_BUSY;
    }
    (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_ACTUATOR, name);
    return efw_registry_remove(&g_actuator_registry, name);
}

size_t efw_actuator_count(void) {
    return efw_registry_require_task_context(&g_actuator_registry) == EFW_OK &&
           efw_registry_require_current(&g_actuator_registry) == EFW_OK
        ? efw_registry_count(&g_actuator_registry) : 0u;
}

size_t efw_actuator_count_by_type(efw_actuator_type_t type) {
    if (efw_registry_require_task_context(&g_actuator_registry) != EFW_OK ||
        efw_registry_require_current(&g_actuator_registry) != EFW_OK) return 0u;
    return efw_registry_count_kind(&g_actuator_registry, (uint32_t)type);
}

void efw_actuator_enumerate(efw_actuator_enumerate_fn fn, void *user) {
    if (!fn || efw_registry_require_task_context(&g_actuator_registry) != EFW_OK ||
        efw_registry_require_current(&g_actuator_registry) != EFW_OK) return;
    if (!efw_registry_enumerate_begin(&g_actuator_registry)) return;
    for (size_t i = 0; i < efw_registry_count(&g_actuator_registry); ++i) {
        fn((const efw_actuator_ops_t *)efw_registry_at(&g_actuator_registry, i), user);
    }
    efw_registry_enumerate_end(&g_actuator_registry);
}

/* ====== IO 绑定查询 ====== */

efw_status_t efw_actuator_bind_hal(const char *actuator_name, const efw_hal_ops_t **out_hal) {
#if EFW_ENABLE_HAL
    const efw_actuator_ops_t *actuator;
    efw_status_t s = efw_actuator_get(actuator_name, &actuator);
    if (s != EFW_OK) return s;
    if ((uint8_t)(actuator->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_HAL) {
        return EFW_ERR_NOT_FOUND;
    }
    return efw_hal_get_by_handle(efw_io_handle_to_hal(actuator->base.io), out_hal);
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
    if ((uint8_t)(actuator->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_HAL) {
        return EFW_ERR_NOT_FOUND;
    }
    *out_hal_handle = efw_io_handle_to_hal(actuator->base.io);
    return EFW_OK;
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
    if ((uint8_t)(actuator->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_COMM) {
        return EFW_ERR_NOT_FOUND;
    }
    return efw_comm_get_by_handle(efw_io_handle_to_comm(actuator->base.io), out_comm);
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
    if ((uint8_t)(actuator->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_COMM) {
        return EFW_ERR_NOT_FOUND;
    }
    *out_comm_handle = efw_io_handle_to_comm(actuator->base.io);
    return EFW_OK;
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
    return ops->base.init ? ops->base.init(ops->base.ctx) : EFW_OK;
}

efw_status_t efw_actuator_init_device_handle(efw_actuator_handle_t handle) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->base.init ? ops->base.init(ops->base.ctx) : EFW_OK;
}

efw_status_t efw_actuator_enable(const char *name) {  /* enable 可空 */
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->enable ? ops->enable(ops->base.ctx) : EFW_OK;
}

efw_status_t efw_actuator_enable_handle(efw_actuator_handle_t handle) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->enable ? ops->enable(ops->base.ctx) : EFW_OK;
}

efw_status_t efw_actuator_disable(const char *name) {  /* disable 可空 */
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(true);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->disable ? ops->disable(ops->base.ctx) : EFW_OK;
}

efw_status_t efw_actuator_disable_handle(efw_actuator_handle_t handle) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(true);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->disable ? ops->disable(ops->base.ctx) : EFW_OK;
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
    return ops->write(ops->base.ctx, cmd, cmd_size);
}

efw_status_t efw_actuator_write_handle(efw_actuator_handle_t handle,
                                       const void *cmd, uint16_t cmd_size) {
    const efw_actuator_ops_t *ops;
    efw_status_t lifecycle_status = actuator_require_command(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_actuator_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    if (!cmd || cmd_size == 0u) return EFW_ERR_INVALID;
    return ops->write(ops->base.ctx, cmd, cmd_size);
}

#endif /* EFW_ENABLE_ACTUATOR */
