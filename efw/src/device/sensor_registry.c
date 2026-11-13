/**
 * @file    sensor_registry.c
 * @brief   Sensor (传感器设备层) 注册表实现
 *
 * 本文件由 EFW_ENABLE_SENSOR 宏控制编译。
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
 *   这种"注册时校验"比"运行时校验"好得多：
 *   如果注册时发现 HAL 不存在，报错就在注册代码那一行——
 *   而运行时报错可能埋在深层的调用链里，调试极其痛苦。
 *
 *   因此初始化顺序必须是：HAL → COMM → SENSOR
 */

#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "efw/core/registry.h"
#include "efw/device/sensor.h"
#include "efw/platform/platform.h"
#include <stdatomic.h>

#if EFW_ENABLE_SENSOR

static const efw_sensor_ops_t *g_sensor_default_pool[EFW_MAX_SENSORS];
static const efw_sensor_ops_t **g_sensors = g_sensor_default_pool;
static size_t g_sensor_cap = EFW_MAX_SENSORS;
static size_t g_sensor_n;
static efw_handle_slot_t g_sensor_handle_slots[EFW_MAX_SENSORS];
static efw_handle_registry_t g_sensor_handles;
static _Atomic(uint8_t) g_sensor_enumerating;

static efw_status_t sensor_registry_require_task_context(void)
{
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    return atomic_load_explicit(&g_sensor_enumerating, memory_order_acquire) != 0u
        ? EFW_ERR_BUSY : EFW_OK;
}

static efw_status_t sensor_registry_require_current(void)
{
    return efw_handle_registry_is_current(&g_sensor_handles)
        ? EFW_OK : EFW_ERR_NOT_READY;
}

static efw_status_t sensor_require_io(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (sensor_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    return state == EFW_LIFECYCLE_SAFE_STOP ? EFW_ERR_INVALID_STATE : EFW_OK;
}

static efw_status_t sensor_registry_require_resettable(void)
{
    if (efw_handle_registry_is_current(&g_sensor_handles) && g_sensor_n != 0u) {
        return EFW_ERR_BUSY;
    }
    return EFW_OK;
}

/* 传感器注册表是设备层的“索引”；真正的数据格式仍由 read 回调约定。 */
efw_status_t efw_sensor_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = sensor_registry_require_task_context();
    if (s != EFW_OK) return s;
    s = sensor_registry_require_resettable();
    if (s != EFW_OK) return s;
    g_sensors = g_sensor_default_pool; g_sensor_cap = EFW_MAX_SENSORS; g_sensor_n = 0;
    atomic_store_explicit(&g_sensor_enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&g_sensor_handles, g_sensor_handle_slots,
                                    EFW_MAX_SENSORS, EFW_HANDLE_TAG_SENSOR);
}
efw_status_t efw_sensor_registry_init_pool(const efw_sensor_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = sensor_registry_require_task_context();
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "sensor", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_SENSORS) return EFW_ERR_RANGE;
    s = sensor_registry_require_resettable();
    if (s != EFW_OK) return s;
    g_sensors = pool; g_sensor_cap = capacity; g_sensor_n = 0;
    atomic_store_explicit(&g_sensor_enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&g_sensor_handles, g_sensor_handle_slots,
                                    EFW_MAX_SENSORS, EFW_HANDLE_TAG_SENSOR);
}

efw_status_t efw_sensor_register(const efw_sensor_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = sensor_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = sensor_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ops || !efw_name_valid(ops->name) || !ops->read ||
        (uint32_t)ops->type > (uint32_t)EFW_SENSOR_CUSTOM) {
        efw_diag_set(EFW_ERR_INVALID, "sensor", 0, "invalid ops");
        return EFW_ERR_INVALID;
    }
    /* 先验证外部引用，再把传感器放入表中，保证注册成功即表示依赖可解析。 */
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
    for (size_t i = 0; i < g_sensor_n; ++i)
        if (efw_name_eq(g_sensors[i]->name, ops->name))
            { efw_diag_set(EFW_ERR_ALREADY_EXISTS, "sensor", ops->name, "duplicate name"); return EFW_ERR_ALREADY_EXISTS; }
    if (g_sensor_n >= g_sensor_cap) { efw_diag_set(EFW_ERR_FULL, "sensor", ops->name, "pool full"); return EFW_ERR_FULL; }
    efw_status_t handle_status = efw_handle_registry_attach(&g_sensor_handles, ops);
    if (handle_status != EFW_OK) return handle_status;
    if (ops->hal_name) {
        efw_status_t dependency_status = efw_dependency_add(
            EFW_DEPENDENCY_SENSOR, ops->name, EFW_DEPENDENCY_HAL, ops->hal_name);
        if (dependency_status != EFW_OK) {
            (void)efw_handle_registry_detach(&g_sensor_handles, ops);
            return dependency_status;
        }
    }
    if (ops->comm_name) {
        efw_status_t dependency_status = efw_dependency_add(
            EFW_DEPENDENCY_SENSOR, ops->name, EFW_DEPENDENCY_COMM, ops->comm_name);
        if (dependency_status != EFW_OK) {
            if (ops->hal_name) {
                (void)efw_dependency_remove(EFW_DEPENDENCY_SENSOR, ops->name,
                                             EFW_DEPENDENCY_HAL, ops->hal_name);
            }
            (void)efw_handle_registry_detach(&g_sensor_handles, ops);
            return dependency_status;
        }
    }
    g_sensors[g_sensor_n++] = ops;
    return EFW_OK;
}

efw_status_t efw_sensor_get(const char *name, const efw_sensor_ops_t **out_ops) {
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (sensor_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (sensor_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_sensor_n; ++i)
        if (efw_name_eq(g_sensors[i]->name, name)) {
            *out_ops = g_sensors[i];
            return EFW_OK;
        }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_sensor_get_handle(const char *name, efw_sensor_handle_t *out_handle) {
    const efw_sensor_ops_t *ops;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    if (sensor_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (sensor_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_sensor_get(name, &ops);
    if (s != EFW_OK) return s;
    return efw_handle_registry_get(&g_sensor_handles, ops, out_handle);
}

efw_status_t efw_sensor_get_by_handle(efw_sensor_handle_t handle,
                                      const efw_sensor_ops_t **out_ops) {
    const void *object;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (sensor_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    s = efw_handle_registry_resolve(&g_sensor_handles, handle, &object);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_sensor_ops_t *)object;
    return EFW_OK;
}

efw_status_t efw_sensor_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = sensor_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = sensor_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_sensor_n; ++i) {
        if (efw_name_eq(g_sensors[i]->name, name)) {
            if (efw_dependency_has_dependents(EFW_DEPENDENCY_SENSOR, name)) {
                return EFW_ERR_BUSY;
            }
            (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_SENSOR, name);
            (void)efw_handle_registry_detach(&g_sensor_handles, g_sensors[i]);
            g_sensors[i] = g_sensors[--g_sensor_n];
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

size_t efw_sensor_count(void) {
    return sensor_registry_require_task_context() == EFW_OK &&
           sensor_registry_require_current() == EFW_OK ? g_sensor_n : 0u;
}

size_t efw_sensor_count_by_type(efw_sensor_type_t type) {
    size_t n = 0;
    if (sensor_registry_require_task_context() != EFW_OK ||
        sensor_registry_require_current() != EFW_OK) return 0u;
    for (size_t i = 0; i < g_sensor_n; ++i)
        if (g_sensors[i]->type == type) ++n;
    return n;
}

void efw_sensor_enumerate(efw_sensor_enumerate_fn fn, void *user) {
    uint8_t expected = 0u;
    if (!fn || sensor_registry_require_task_context() != EFW_OK ||
        sensor_registry_require_current() != EFW_OK) return;
    if (!atomic_compare_exchange_strong_explicit(
            &g_sensor_enumerating, &expected, 1u,
            memory_order_acq_rel, memory_order_acquire)) return;
    for (size_t i = 0; i < g_sensor_n; ++i) {
        fn(g_sensors[i], user);
    }
    atomic_store_explicit(&g_sensor_enumerating, 0u, memory_order_release);
}

/* ====== IO 绑定查询：传感器名 → HAL/COMM ====== */

efw_status_t efw_sensor_bind_hal(const char *sensor_name, const efw_hal_ops_t **out_hal) {
#if EFW_ENABLE_HAL
    const efw_sensor_ops_t *sensor;
    efw_status_t s = efw_sensor_get(sensor_name, &sensor);
    if (s != EFW_OK) return s;
    if (!sensor->hal_name) return EFW_ERR_NOT_FOUND;
    return efw_hal_get(sensor->hal_name, out_hal);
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
    if (!sensor->hal_name) return EFW_ERR_NOT_FOUND;
    return efw_hal_get_handle(sensor->hal_name, out_hal_handle);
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
    if (!sensor->comm_name) return EFW_ERR_NOT_FOUND;
    return efw_comm_get(sensor->comm_name, out_comm);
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
    if (!sensor->comm_name) return EFW_ERR_NOT_FOUND;
    return efw_comm_get_handle(sensor->comm_name, out_comm_handle);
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
    return ops->init ? ops->init(ops->ctx) : EFW_OK;
}

efw_status_t efw_sensor_init_device_handle(efw_sensor_handle_t handle) {
    const efw_sensor_ops_t *ops;
    efw_status_t lifecycle_status = sensor_require_io();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_sensor_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->init ? ops->init(ops->ctx) : EFW_OK;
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
    return ops->read(ops->ctx, out, out_size);
}

efw_status_t efw_sensor_read_handle(efw_sensor_handle_t handle, void *out, uint16_t out_size) {
    const efw_sensor_ops_t *ops;
    efw_status_t lifecycle_status = sensor_require_io();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!out || out_size == 0u) return EFW_ERR_INVALID;
    efw_status_t s = efw_sensor_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->read(ops->ctx, out, out_size);
}

#endif /* EFW_ENABLE_SENSOR */
