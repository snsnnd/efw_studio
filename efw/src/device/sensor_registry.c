/**
 * @file    sensor_registry.c
 * @brief   Sensor (传感器设备层) 注册表实现
 *
 * 本文件由 EFW_ENABLE_SENSOR 宏控制编译。注册/查找/枚举逻辑由
 * internal/registry.h 的通用模板承担；本层保留双重 IO 绑定校验与
 * read/init 便捷调用。
 *
 * =========================================================================
 * ★ 注册时双重 IO 绑定校验 (核心安全机制)
 * =========================================================================
 *
 *   传感器可绑定 HAL (如 ADC 读电压) 和/或 COMM (如 I2C 读寄存器)。
 *   注册时立即验证引用的 hal_name/comm_name 是否在对应注册表中存在：
 *
 *     - HAL 存在 → 注册继续；不存在 → EFW_ERR_NOT_FOUND，拒绝注册
 *     - COMM 存在 → 注册继续；不存在 → 同上
 *     - HAL 禁用 (EFW_ENABLE_HAL=0) 但传感器绑定 hal_name → EFW_ERR_INVALID
 *     - COMM 禁用 (EFW_ENABLE_COMM=0) 但传感器绑定 comm_name → 同上
 *     - 两者都不绑 → 纯虚拟传感器，跳过校验，允许注册
 *
 *   因此初始化顺序必须是：HAL → COMM → SENSOR
 */

#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "efw/device/sensor.h"
#include "efw/platform/platform.h"
#include "internal/registry.h"
#include "internal/io_internal.h"
#include <stdatomic.h>

#if EFW_ENABLE_SENSOR

static efw_registry_entry_t g_sensor_entries[EFW_MAX_SENSORS];
static const efw_sensor_ops_t *g_sensor_default_pool[EFW_MAX_SENSORS];
static efw_handle_slot_t g_sensor_handle_slots[EFW_MAX_SENSORS];
static _Atomic(uint8_t) g_sensor_enumerating;
static efw_registry_t g_sensor_registry = {
    .entries = g_sensor_entries,
    .pool = (const void **)g_sensor_default_pool,
    .capacity = EFW_MAX_SENSORS,
    .handle_slots = g_sensor_handle_slots,
    .handle_capacity = EFW_MAX_SENSORS,
    .enumerating = &g_sensor_enumerating,
    .handle_tag = EFW_HANDLE_TAG_SENSOR
};

static efw_status_t sensor_require_io(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (efw_registry_require_task_context(&g_sensor_registry) != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    return state == EFW_LIFECYCLE_SAFE_STOP ? EFW_ERR_INVALID_STATE : EFW_OK;
}

/* 传感器注册表是设备层的“索引”；真正的数据格式仍由 read 回调约定。 */
efw_status_t efw_sensor_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_sensor_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_resettable(&g_sensor_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_sensor_registry, g_sensor_entries,
                           (const void **)g_sensor_default_pool, EFW_MAX_SENSORS,
                           g_sensor_handle_slots, EFW_MAX_SENSORS,
                           &g_sensor_enumerating, EFW_HANDLE_TAG_SENSOR);
    return efw_registry_reset(&g_sensor_registry);
}
efw_status_t efw_sensor_registry_init_pool(const efw_sensor_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_sensor_registry);
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "sensor", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_SENSORS) return EFW_ERR_RANGE;
    s = efw_registry_require_resettable(&g_sensor_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_sensor_registry, g_sensor_entries,
                           (const void **)pool, capacity,
                           g_sensor_handle_slots, EFW_MAX_SENSORS,
                           &g_sensor_enumerating, EFW_HANDLE_TAG_SENSOR);
    return efw_registry_reset(&g_sensor_registry);
}

efw_status_t efw_sensor_register(const efw_sensor_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_sensor_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_sensor_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ops || ops->base.kind != EFW_DEVICE_KIND_SENSOR ||
        !efw_name_valid(ops->base.name) || !ops->read ||
        (uint32_t)ops->type > (uint32_t)EFW_SENSOR_CUSTOM) {
        efw_diag_set(EFW_ERR_INVALID, "sensor", 0, "invalid ops");
        return EFW_ERR_INVALID;
    }
    /* 先验证 IO 绑定，再把传感器放入表中，保证注册成功即表示依赖可解析。 */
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
    efw_status_t s = efw_registry_add(&g_sensor_registry, ops->base.name,
                                      (uint32_t)ops->type, ops);
    if (s == EFW_ERR_ALREADY_EXISTS) {
        efw_diag_set(EFW_ERR_ALREADY_EXISTS, "sensor", ops->base.name, "duplicate name");
        return s;
    }
    if (s == EFW_ERR_FULL) {
        efw_diag_set(EFW_ERR_FULL, "sensor", ops->base.name, "pool full");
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
                    EFW_DEPENDENCY_SENSOR, ops->base.name,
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
                    EFW_DEPENDENCY_SENSOR, ops->base.name,
                    EFW_DEPENDENCY_COMM, comm->base.name);
            }
#endif
        }
        if (dependency_status != EFW_OK) {
            (void)efw_registry_remove(&g_sensor_registry, ops->base.name);
            return dependency_status;
        }
    }
    return EFW_OK;
}

efw_status_t efw_sensor_get(const char *name, const efw_sensor_ops_t **out_ops) {
    const void *ops;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_find(&g_sensor_registry, name, &ops);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_sensor_ops_t *)ops;
    return EFW_OK;
}

efw_status_t efw_sensor_get_handle(const char *name, efw_sensor_handle_t *out_handle) {
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_registry_require_task_context(&g_sensor_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_current(&g_sensor_registry);
    if (s != EFW_OK) return s;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    return efw_registry_get_handle(&g_sensor_registry, name, out_handle);
}

efw_status_t efw_sensor_get_by_handle(efw_sensor_handle_t handle,
                                      const efw_sensor_ops_t **out_ops) {
    const void *object;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_get_by_handle(&g_sensor_registry, handle, &object);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_sensor_ops_t *)object;
    return EFW_OK;
}

efw_status_t efw_sensor_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_sensor_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_sensor_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    if (efw_dependency_has_dependents(EFW_DEPENDENCY_SENSOR, name)) {
        return EFW_ERR_BUSY;
    }
    (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_SENSOR, name);
    return efw_registry_remove(&g_sensor_registry, name);
}

size_t efw_sensor_count(void) {
    return efw_registry_require_task_context(&g_sensor_registry) == EFW_OK &&
           efw_registry_require_current(&g_sensor_registry) == EFW_OK
        ? efw_registry_count(&g_sensor_registry) : 0u;
}

size_t efw_sensor_count_by_type(efw_sensor_type_t type) {
    if (efw_registry_require_task_context(&g_sensor_registry) != EFW_OK ||
        efw_registry_require_current(&g_sensor_registry) != EFW_OK) return 0u;
    return efw_registry_count_kind(&g_sensor_registry, (uint32_t)type);
}

void efw_sensor_enumerate(efw_sensor_enumerate_fn fn, void *user) {
    if (!fn || efw_registry_require_task_context(&g_sensor_registry) != EFW_OK ||
        efw_registry_require_current(&g_sensor_registry) != EFW_OK) return;
    if (!efw_registry_enumerate_begin(&g_sensor_registry)) return;
    for (size_t i = 0; i < efw_registry_count(&g_sensor_registry); ++i) {
        fn((const efw_sensor_ops_t *)efw_registry_at(&g_sensor_registry, i), user);
    }
    efw_registry_enumerate_end(&g_sensor_registry);
}

/* ====== IO 绑定查询：传感器名 → HAL/COMM ====== */

efw_status_t efw_sensor_bind_hal(const char *sensor_name, const efw_hal_ops_t **out_hal) {
#if EFW_ENABLE_HAL
    const efw_sensor_ops_t *sensor;
    efw_status_t s = efw_sensor_get(sensor_name, &sensor);
    if (s != EFW_OK) return s;
    if ((uint8_t)(sensor->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_HAL) {
        return EFW_ERR_NOT_FOUND;
    }
    return efw_hal_get_by_handle(efw_io_handle_to_hal(sensor->base.io), out_hal);
#else
    EFW_UNUSED(sensor_name); EFW_UNUSED(out_hal);
    return EFW_ERR_INVALID;
#endif
}

efw_status_t efw_sensor_bind_hal_handle(efw_sensor_handle_t sensor_handle,
                                        efw_hal_handle_t *out_hal_handle) {
#if EFW_ENABLE_HAL
    const efw_sensor_ops_t *sensor;
    efw_status_t s;
    if (!out_hal_handle) return EFW_ERR_INVALID;
    *out_hal_handle = 0u;
    s = efw_sensor_get_by_handle(sensor_handle, &sensor);
    if (s != EFW_OK) return s;
    if ((uint8_t)(sensor->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_HAL) {
        return EFW_ERR_NOT_FOUND;
    }
    *out_hal_handle = efw_io_handle_to_hal(sensor->base.io);
    return EFW_OK;
#else
    EFW_UNUSED(sensor_handle); EFW_UNUSED(out_hal_handle);
    return EFW_ERR_INVALID;
#endif
}

efw_status_t efw_sensor_bind_comm(const char *sensor_name, const efw_comm_ops_t **out_comm) {
#if EFW_ENABLE_COMM
    const efw_sensor_ops_t *sensor;
    efw_status_t s = efw_sensor_get(sensor_name, &sensor);
    if (s != EFW_OK) return s;
    if ((uint8_t)(sensor->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_COMM) {
        return EFW_ERR_NOT_FOUND;
    }
    return efw_comm_get_by_handle(efw_io_handle_to_comm(sensor->base.io), out_comm);
#else
    EFW_UNUSED(sensor_name); EFW_UNUSED(out_comm);
    return EFW_ERR_INVALID;
#endif
}

efw_status_t efw_sensor_bind_comm_handle(efw_sensor_handle_t sensor_handle,
                                         efw_comm_handle_t *out_comm_handle) {
#if EFW_ENABLE_COMM
    const efw_sensor_ops_t *sensor;
    efw_status_t s;
    if (!out_comm_handle) return EFW_ERR_INVALID;
    *out_comm_handle = 0u;
    s = efw_sensor_get_by_handle(sensor_handle, &sensor);
    if (s != EFW_OK) return s;
    if ((uint8_t)(sensor->base.io >> EFW_HANDLE_TAG_SHIFT) != EFW_HANDLE_TAG_COMM) {
        return EFW_ERR_NOT_FOUND;
    }
    *out_comm_handle = efw_io_handle_to_comm(sensor->base.io);
    return EFW_OK;
#else
    EFW_UNUSED(sensor_handle); EFW_UNUSED(out_comm_handle);
    return EFW_ERR_INVALID;
#endif
}

/* ====== 便捷操作 ====== */

/** 初始化传感器 (init 可空) */
efw_status_t efw_sensor_init_device(const char *name) {
    const efw_sensor_ops_t *ops;
    efw_status_t lifecycle_status = sensor_require_io();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_sensor_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->base.init ? ops->base.init(ops->base.ctx) : EFW_OK;
}

efw_status_t efw_sensor_init_device_handle(efw_sensor_handle_t handle) {
    const efw_sensor_ops_t *ops;
    efw_status_t lifecycle_status = sensor_require_io();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_sensor_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->base.init ? ops->base.init(ops->base.ctx) : EFW_OK;
}

/**
 * @brief 读取传感器数据 ★ 最常用 API
 * 按名称查找传感器 → 调用 read 回调 → 结果写入 out。
 */
efw_status_t efw_sensor_read(const char *name, void *out, uint16_t out_size) {
    const efw_sensor_ops_t *ops;
    efw_status_t lifecycle_status = sensor_require_io();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!out || out_size == 0u) return EFW_ERR_INVALID;
    efw_status_t s = efw_sensor_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->read(ops->base.ctx, out, out_size);
}

efw_status_t efw_sensor_read_handle(efw_sensor_handle_t handle, void *out, uint16_t out_size) {
    const efw_sensor_ops_t *ops;
    efw_status_t lifecycle_status = sensor_require_io();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!out || out_size == 0u) return EFW_ERR_INVALID;
    efw_status_t s = efw_sensor_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->read(ops->base.ctx, out, out_size);
}

#endif /* EFW_ENABLE_SENSOR */
