/**
 * @file    hal_registry.c
 * @brief   HAL (硬件抽象层) 注册表实现
 *
 * 本文件实现 HAL 层的完整注册表：初始化、注册、查找、统计、便捷操作。
 * 由 EFW_ENABLE_HAL 宏控制编译。注册/查找/枚举逻辑由
 * internal/registry.h 的通用模板承担，本层只保留 HAL 类型校验与
 * read/write/ioctl 便捷调用。
 */

#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "efw/hal/hal.h"
#include "efw/platform/platform.h"
#include "internal/registry.h"
#include <stdatomic.h>

#if EFW_ENABLE_HAL  /**< 编译开关：0 时整个文件被跳过 */

/** HAL 注册表——metadata + typed pool，每个元素指向用户分配的 efw_hal_ops_t */
static efw_registry_entry_t g_hal_entries[EFW_MAX_HALS];
static const efw_hal_ops_t *g_hal_default_pool[EFW_MAX_HALS];
static efw_handle_slot_t g_hal_handle_slots[EFW_MAX_HALS];
static _Atomic(uint8_t) g_hal_enumerating;
static efw_registry_t g_hal_registry = {
    .entries = g_hal_entries,
    .pool = (const void **)g_hal_default_pool,
    .capacity = EFW_MAX_HALS,
    .handle_slots = g_hal_handle_slots,
    .handle_capacity = EFW_MAX_HALS,
    .enumerating = &g_hal_enumerating,
    .handle_tag = EFW_HANDLE_TAG_HAL
};

static efw_status_t hal_require_io(bool allow_safe_stop)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (efw_registry_require_task_context(&g_hal_registry) != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (state == EFW_LIFECYCLE_SAFE_STOP && !allow_safe_stop) {
        return EFW_ERR_INVALID_STATE;
    }
    return EFW_OK;
}

/* ====== 初始化：计数归零即清空 ======
 * init_pool 允许应用把指针槽位放到自己的内存段中，但 HAL ops 对象本身
 * 仍然由应用拥有。框架只写入槽位，不会复制或释放对象。
 */

efw_status_t efw_hal_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_hal_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_resettable(&g_hal_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_hal_registry, g_hal_entries,
                           (const void **)g_hal_default_pool, EFW_MAX_HALS,
                           g_hal_handle_slots, EFW_MAX_HALS,
                           &g_hal_enumerating, EFW_HANDLE_TAG_HAL);
    return efw_registry_reset(&g_hal_registry);
}
efw_status_t efw_hal_registry_init_pool(const efw_hal_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_hal_registry);
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "hal", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_HALS) return EFW_ERR_RANGE;
    s = efw_registry_require_resettable(&g_hal_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_hal_registry, g_hal_entries,
                           (const void **)pool, capacity,
                           g_hal_handle_slots, EFW_MAX_HALS,
                           &g_hal_enumerating, EFW_HANDLE_TAG_HAL);
    return efw_registry_reset(&g_hal_registry);
}

/* ====== 注册：校验 → 模板查重/容量/handle ====== */

efw_status_t efw_hal_register(const efw_hal_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_hal_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_hal_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    /* 注册是“验证 -> 查重 -> 容量检查 -> 保存指针”的原子逻辑序列。 */
    if (!ops || !efw_name_valid(ops->name) ||
        (uint32_t)ops->type > (uint32_t)EFW_HAL_CUSTOM) {
        efw_diag_set(EFW_ERR_INVALID, "hal", 0, "invalid ops");
        return EFW_ERR_INVALID;
    }
    efw_status_t s = efw_registry_add(&g_hal_registry, ops->name,
                                      (uint32_t)ops->type, ops);
    if (s == EFW_ERR_ALREADY_EXISTS) {
        efw_diag_set(EFW_ERR_ALREADY_EXISTS, "hal", ops->name, "duplicate name");
    } else if (s == EFW_ERR_FULL) {
        efw_diag_set(EFW_ERR_FULL, "hal", ops->name, "pool full");
    }
    return s;
}

/* ====== 查找 + 统计 ====== */

efw_status_t efw_hal_get(const char *name, const efw_hal_ops_t **out_ops) {
    const void *ops;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_find(&g_hal_registry, name, &ops);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_hal_ops_t *)ops;
    return EFW_OK;
}

efw_status_t efw_hal_get_handle(const char *name, efw_hal_handle_t *out_handle) {
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_registry_require_task_context(&g_hal_registry);
    if (s != EFW_OK) return s;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    return efw_registry_get_handle(&g_hal_registry, name, out_handle);
}

efw_status_t efw_hal_get_by_handle(efw_hal_handle_t handle, const efw_hal_ops_t **out_ops) {
    const void *ops;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_get_by_handle(&g_hal_registry, handle, &ops);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_hal_ops_t *)ops;
    return EFW_OK;
}

efw_status_t efw_hal_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_hal_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_hal_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    /* 采用末尾元素填洞，删除后的遍历顺序不保证保持原顺序。 */
    if (efw_dependency_has_dependents(EFW_DEPENDENCY_HAL, name)) {
        return EFW_ERR_BUSY;
    }
    (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_HAL, name);
    return efw_registry_remove(&g_hal_registry, name);
}

size_t efw_hal_count(void) {
    return efw_registry_require_task_context(&g_hal_registry) == EFW_OK &&
           efw_registry_require_current(&g_hal_registry) == EFW_OK
        ? efw_registry_count(&g_hal_registry) : 0u;
}

size_t efw_hal_count_by_type(efw_hal_type_t type) {
    if (efw_registry_require_task_context(&g_hal_registry) != EFW_OK ||
        efw_registry_require_current(&g_hal_registry) != EFW_OK) return 0u;
    return efw_registry_count_kind(&g_hal_registry, (uint32_t)type);
}

void efw_hal_enumerate(efw_hal_enumerate_fn fn, void *user) {
    if (!fn || efw_registry_require_task_context(&g_hal_registry) != EFW_OK ||
        efw_registry_require_current(&g_hal_registry) != EFW_OK) return;
    if (!efw_registry_enumerate_begin(&g_hal_registry)) return;
    for (size_t i = 0; i < efw_registry_count(&g_hal_registry); ++i) {
        fn((const efw_hal_ops_t *)efw_registry_at(&g_hal_registry, i), user);
    }
    efw_registry_enumerate_end(&g_hal_registry);
}

/* ====== 便捷操作：查找 + 调用回调 ====== */

efw_status_t efw_hal_init_device(const char *name) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->init ? ops->init(ops->ctx) : EFW_OK;  /* init 可空 */
}

efw_status_t efw_hal_init_device_handle(efw_hal_handle_t handle) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->init ? ops->init(ops->ctx) : EFW_OK;
}

/**
 * @brief 通过 HAL 读取数据
 *
 * read 接收 buf(缓冲区)、len(期望)、actual(实际读取字节数，输出参数)。
 * actual 让调用方知道实际读了多少——对 UART/SPI 等流式接口很重要。
 */
efw_status_t efw_hal_read(const char *name, void *buf, uint16_t len, uint16_t *actual) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get(name, &ops);
    if (s != EFW_OK) return s;
    if (!ops->read) return EFW_ERR_INVALID;  /* read 是核心功能，不能为空 */
    return ops->read(ops->ctx, buf, len, actual);
}

efw_status_t efw_hal_read_handle(efw_hal_handle_t handle, void *buf, uint16_t len, uint16_t *actual) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    if (!ops->read) return EFW_ERR_INVALID;
    return ops->read(ops->ctx, buf, len, actual);
}

/**
 * @brief 通过 HAL 写入数据
 */
efw_status_t efw_hal_write(const char *name, const void *buf, uint16_t len, uint16_t *actual) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get(name, &ops);
    if (s != EFW_OK) return s;
    if (!ops->write) return EFW_ERR_INVALID;
    return ops->write(ops->ctx, buf, len, actual);
}

efw_status_t efw_hal_write_handle(efw_hal_handle_t handle, const void *buf, uint16_t len, uint16_t *actual) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    if (!ops->write) return EFW_ERR_INVALID;
    return ops->write(ops->ctx, buf, len, actual);
}

/**
 * @brief 通过 HAL 执行 IO 控制命令
 *
 * cmd=命令码 (用户自定义)，arg=参数指针。
 * 万能控制接口——避免了为每个配置项（波特率、通道、模式）定义专用 API。
 */
efw_status_t efw_hal_ioctl(const char *name, uint32_t cmd, void *arg) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get(name, &ops);
    if (s != EFW_OK) return s;
    if (!ops->ioctl) return EFW_ERR_INVALID;
    return ops->ioctl(ops->ctx, cmd, arg);
}

efw_status_t efw_hal_ioctl_handle(efw_hal_handle_t handle, uint32_t cmd, void *arg) {
    const efw_hal_ops_t *ops;
    efw_status_t lifecycle_status = hal_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_hal_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    if (!ops->ioctl) return EFW_ERR_INVALID;
    return ops->ioctl(ops->ctx, cmd, arg);
}

#endif /* EFW_ENABLE_HAL */
