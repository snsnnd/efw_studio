/**
 * @file    comm_registry.c
 * @brief   COMM (通信抽象层) 注册表实现
 *
 * 本文件由 EFW_ENABLE_COMM 宏控制编译。注册/查找/枚举逻辑由
 * internal/registry.h 的通用模板承担，本层保留 COMM 校验、HAL 绑定
 * 依赖与 send/recv 便捷调用。
 *
 * =========================================================================
 * HAL vs COMM 的职责划分
 * =========================================================================
 *
 *   HAL  : 怎么发一个字节 (寄存器操作、移位、等标志位)
 *   COMM : 怎么组织一次通信 (帧格式、地址、校验、超时、重传)
 *
 * =========================================================================
 * ★ 注册时 HAL 绑定校验 (重要安全机制)
 * =========================================================================
 *
 *   COMM 注册时若指定 hal_name，框架立即在 HAL 表中查找。
 *   HAL 不存在 → 返回 EFW_ERR_NOT_FOUND，拒绝注册。
 *   这确保了运行时不会有 "引用了不存在的 HAL" 的隐蔽 bug。
 */

#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "efw/comm/comm.h"
#include "efw/platform/platform.h"
#include "internal/registry.h"
#include <stdatomic.h>

#if EFW_ENABLE_COMM  /**< 编译开关：0 时整个文件被跳过 */

/** COMM 注册表——metadata + typed pool */
static efw_registry_entry_t g_comm_entries[EFW_MAX_COMMS];
static const efw_comm_ops_t *g_comm_default_pool[EFW_MAX_COMMS];
static efw_handle_slot_t g_comm_handle_slots[EFW_MAX_COMMS];
static _Atomic(uint8_t) g_comm_enumerating;
static efw_registry_t g_comm_registry = {
    .entries = g_comm_entries,
    .pool = (const void **)g_comm_default_pool,
    .capacity = EFW_MAX_COMMS,
    .handle_slots = g_comm_handle_slots,
    .handle_capacity = EFW_MAX_COMMS,
    .enumerating = &g_comm_enumerating,
    .handle_tag = EFW_HANDLE_TAG_COMM
};

static efw_status_t comm_require_io(bool allow_safe_stop)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (efw_registry_require_task_context(&g_comm_registry) != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (state == EFW_LIFECYCLE_SAFE_STOP && !allow_safe_stop) {
        return EFW_ERR_INVALID_STATE;
    }
    return EFW_OK;
}

/* ====== 初始化 ======
 * COMM 的注册表只存放协议对象指针；hal_name 是跨注册表的逻辑外键。
 */

efw_status_t efw_comm_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_comm_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_resettable(&g_comm_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_comm_registry, g_comm_entries,
                           (const void **)g_comm_default_pool, EFW_MAX_COMMS,
                           g_comm_handle_slots, EFW_MAX_COMMS,
                           &g_comm_enumerating, EFW_HANDLE_TAG_COMM);
    return efw_registry_reset(&g_comm_registry);
}
efw_status_t efw_comm_registry_init_pool(const efw_comm_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_comm_registry);
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "comm", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_COMMS) return EFW_ERR_RANGE;
    s = efw_registry_require_resettable(&g_comm_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_comm_registry, g_comm_entries,
                           (const void **)pool, capacity,
                           g_comm_handle_slots, EFW_MAX_COMMS,
                           &g_comm_enumerating, EFW_HANDLE_TAG_COMM);
    return efw_registry_reset(&g_comm_registry);
}

/* ====== 注册 (含 HAL 绑定校验) ====== */

efw_status_t efw_comm_register(const efw_comm_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_comm_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_comm_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    /* send/recv 是协议层不可缺少的两个方向；open/close 则允许为空。 */
    if (!ops || !efw_name_valid(ops->name) || !ops->send || !ops->recv ||
        (uint32_t)ops->type > (uint32_t)EFW_COMM_CUSTOM) {
        return EFW_ERR_INVALID;
    }

    /* ★ 注册时 HAL 绑定校验：尽早失败，避免运行期才发现断链。 */
    if (ops->hal_name) {
#if EFW_ENABLE_HAL
        const efw_hal_ops_t *hal;
        efw_status_t s = efw_hal_get(ops->hal_name, &hal);  /* 在 HAL 表中查找 */
        if (s != EFW_OK) return s;                           /* 找不到 → 拒绝注册 */
#else
        return EFW_ERR_INVALID;  /* HAL 禁用，无法绑定 */
#endif
    }

    efw_status_t s = efw_registry_add(&g_comm_registry, ops->name,
                                      (uint32_t)ops->type, ops);
    if (s != EFW_OK) return s;
    if (ops->hal_name) {
        efw_status_t dependency_status = efw_dependency_add(
            EFW_DEPENDENCY_COMM, ops->name, EFW_DEPENDENCY_HAL, ops->hal_name);
        if (dependency_status != EFW_OK) {
            (void)efw_registry_remove(&g_comm_registry, ops->name);
            return dependency_status;
        }
    }
    return EFW_OK;
}

/* ====== 查找 + 统计 ====== */

efw_status_t efw_comm_get(const char *name, const efw_comm_ops_t **out_ops) {
    const void *ops;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_find(&g_comm_registry, name, &ops);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_comm_ops_t *)ops;
    return EFW_OK;
}

efw_status_t efw_comm_get_handle(const char *name, efw_comm_handle_t *out_handle) {
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_registry_require_task_context(&g_comm_registry);
    if (s != EFW_OK) return s;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    return efw_registry_get_handle(&g_comm_registry, name, out_handle);
}

efw_status_t efw_comm_get_by_handle(efw_comm_handle_t handle, const efw_comm_ops_t **out_ops) {
    const void *ops;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_get_by_handle(&g_comm_registry, handle, &ops);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_comm_ops_t *)ops;
    return EFW_OK;
}

efw_status_t efw_comm_unregister(const char *name)
{
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_comm_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_comm_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    if (efw_dependency_has_dependents(EFW_DEPENDENCY_COMM, name)) {
        return EFW_ERR_BUSY;
    }
    (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_COMM, name);
    return efw_registry_remove(&g_comm_registry, name);
}

size_t efw_comm_count_by_type(efw_comm_type_t type) {
    if (efw_registry_require_task_context(&g_comm_registry) != EFW_OK ||
        efw_registry_require_current(&g_comm_registry) != EFW_OK) return 0u;
    return efw_registry_count_kind(&g_comm_registry, (uint32_t)type);
}

void efw_comm_enumerate(efw_comm_enumerate_fn fn, void *user) {
    if (!fn || efw_registry_require_task_context(&g_comm_registry) != EFW_OK ||
        efw_registry_require_current(&g_comm_registry) != EFW_OK) return;
    if (!efw_registry_enumerate_begin(&g_comm_registry)) return;
    for (size_t i = 0; i < efw_registry_count(&g_comm_registry); ++i) {
        fn((const efw_comm_ops_t *)efw_registry_at(&g_comm_registry, i), user);
    }
    efw_registry_enumerate_end(&g_comm_registry);
}

/* ====== HAL 绑定查询：查 COMM→查 hal_name→查 HAL ====== */

efw_status_t efw_comm_bind_hal(const char *comm_name, const efw_hal_ops_t **out_hal) {
#if EFW_ENABLE_HAL
    const efw_comm_ops_t *comm;
    efw_status_t s = efw_comm_get(comm_name, &comm);  /* 找到 COMM */
    if (s != EFW_OK) return s;
    if (!comm->hal_name) return EFW_ERR_NOT_FOUND;     /* 该 COMM 无 HAL 绑定 */
    return efw_hal_get(comm->hal_name, out_hal);       /* 通过 hal_name 查 HAL */
#else
    EFW_UNUSED(comm_name);
    EFW_UNUSED(out_hal);
    return EFW_ERR_INVALID;  /* HAL 禁用，无 HAL 可查 */
#endif
}

efw_status_t efw_comm_bind_hal_handle(efw_comm_handle_t comm_handle,
                                      efw_hal_handle_t *out_hal_handle) {
#if EFW_ENABLE_HAL
    const efw_comm_ops_t *comm;
    efw_status_t s;
    if (!out_hal_handle) return EFW_ERR_INVALID;
    *out_hal_handle = 0u;
    s = efw_comm_get_by_handle(comm_handle, &comm);
    if (s != EFW_OK) return s;
    if (!comm->hal_name) return EFW_ERR_NOT_FOUND;
    return efw_hal_get_handle(comm->hal_name, out_hal_handle);
#else
    EFW_UNUSED(comm_handle);
    EFW_UNUSED(out_hal_handle);
    return EFW_ERR_INVALID;
#endif
}

/* ====== 便捷操作 ====== */

efw_status_t efw_comm_open(const char *name) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->open ? ops->open(ops->ctx) : EFW_OK;  /* open 可空 */
}

efw_status_t efw_comm_open_handle(efw_comm_handle_t handle) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->open ? ops->open(ops->ctx) : EFW_OK;
}

efw_status_t efw_comm_close(const char *name) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(true);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->close ? ops->close(ops->ctx) : EFW_OK;  /* close 可空 */
}

efw_status_t efw_comm_close_handle(efw_comm_handle_t handle) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(true);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->close ? ops->close(ops->ctx) : EFW_OK;
}

/**
 * @brief 发送数据——send 必填 (注册时已校验)
 * actual 输出参数告知实际发送字节数；非阻塞模式下 len > actual 是正常的。
 */
efw_status_t efw_comm_send(const char *name, const uint8_t *data, uint16_t len, uint16_t *actual) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->send(ops->ctx, data, len, actual);
}

efw_status_t efw_comm_send_handle(efw_comm_handle_t handle, const uint8_t *data,
                                  uint16_t len, uint16_t *actual) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->send(ops->ctx, data, len, actual);
}

/**
 * @brief 接收数据——recv 必填 (注册时已校验)
 */
efw_status_t efw_comm_recv(const char *name, uint8_t *data, uint16_t len, uint16_t *actual) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get(name, &ops);
    if (s != EFW_OK) return s;
    return ops->recv(ops->ctx, data, len, actual);
}

efw_status_t efw_comm_recv_handle(efw_comm_handle_t handle, uint8_t *data,
                                  uint16_t len, uint16_t *actual) {
    const efw_comm_ops_t *ops;
    efw_status_t lifecycle_status = comm_require_io(false);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    efw_status_t s = efw_comm_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return ops->recv(ops->ctx, data, len, actual);
}

#endif /* EFW_ENABLE_COMM */
