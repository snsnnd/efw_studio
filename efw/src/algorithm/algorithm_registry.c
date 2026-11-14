#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "efw/algorithm/registry.h"
#include "efw/platform/platform.h"
#include "internal/registry.h"
#include <stdatomic.h>

#if EFW_ENABLE_ALGORITHM

static efw_registry_entry_t g_algo_entries[EFW_MAX_ALGOS];
static const efw_algo_ops_t *g_algo_default_pool[EFW_MAX_ALGOS];
static efw_handle_slot_t g_algo_handle_slots[EFW_MAX_ALGOS];
static efw_execution_guard_t g_algo_execution_guards[EFW_MAX_ALGOS];
static _Atomic(uint8_t) g_algo_enumerating;
static efw_registry_t g_algo_registry = {
    .entries = g_algo_entries,
    .pool = (const void **)g_algo_default_pool,
    .capacity = EFW_MAX_ALGOS,
    .handle_slots = g_algo_handle_slots,
    .handle_capacity = EFW_MAX_ALGOS,
    .enumerating = &g_algo_enumerating,
    .handle_tag = EFW_HANDLE_TAG_ALGORITHM
};

static efw_status_t algorithm_require_run(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    efw_status_t s = efw_registry_require_task_context(&g_algo_registry);
    if (s != EFW_OK) return s;
    return state == EFW_LIFECYCLE_SAFE_STOP ? EFW_ERR_INVALID_STATE : EFW_OK;
}

static size_t algorithm_index_of(const efw_algo_ops_t *ops)
{
    size_t count = efw_registry_count(&g_algo_registry);
    for (size_t i = 0u; i < count; ++i) {
        if (efw_registry_at(&g_algo_registry, i) == (const void *)ops) return i;
    }
    return count;
}

static efw_status_t algorithm_run_ops(const efw_algo_ops_t *ops,
                                      const void *in,
                                      uint16_t in_size,
                                      void *out,
                                      uint16_t out_size)
{
    size_t index;
    efw_status_t status;
    efw_status_t release_status;

    if (!ops) return EFW_ERR_INVALID;
    index = algorithm_index_of(ops);
    if (index >= efw_registry_count(&g_algo_registry)) return EFW_ERR_INVALID_HANDLE;
    status = efw_execution_guard_try_acquire(&g_algo_execution_guards[index], ops);
    if (status != EFW_OK) return status;
    status = ops->base.run(ops->base.ctx, in, in_size, out, out_size);
    release_status = efw_execution_guard_release(&g_algo_execution_guards[index], ops);
    return release_status == EFW_OK ? status : release_status;
}

/* 算法注册表只管理算法入口和 ctx，不解释 in/out 的具体数据类型。 */
efw_status_t efw_algo_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_algo_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_resettable(&g_algo_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_algo_registry, g_algo_entries,
                           (const void **)g_algo_default_pool, EFW_MAX_ALGOS,
                           g_algo_handle_slots, EFW_MAX_ALGOS,
                           &g_algo_enumerating, EFW_HANDLE_TAG_ALGORITHM);
    return efw_registry_reset(&g_algo_registry);
}
efw_status_t efw_algo_registry_init_pool(const efw_algo_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_registry_require_task_context(&g_algo_registry);
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "algo", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_ALGOS) return EFW_ERR_RANGE;
    s = efw_registry_require_resettable(&g_algo_registry);
    if (s != EFW_OK) return s;
    efw_registry_configure(&g_algo_registry, g_algo_entries,
                           (const void **)pool, capacity,
                           g_algo_handle_slots, EFW_MAX_ALGOS,
                           &g_algo_enumerating, EFW_HANDLE_TAG_ALGORITHM);
    return efw_registry_reset(&g_algo_registry);
}

efw_status_t efw_algo_register(const efw_algo_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_algo_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_algo_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ops || ops->base.kind != EFW_COMPUTE_KIND_ALGORITHM ||
        !efw_name_valid(ops->base.name) || !ops->base.run ||
        (uint32_t)ops->type > (uint32_t)EFW_ALGO_CUSTOM) {
        efw_diag_set(EFW_ERR_INVALID, "algo", 0, "invalid ops");
        return EFW_ERR_INVALID;
    }
    lifecycle_status = efw_registry_add(&g_algo_registry, ops->base.name,
                                        (uint32_t)ops->type, ops);
    if (lifecycle_status == EFW_ERR_ALREADY_EXISTS) {
        efw_diag_set(EFW_ERR_ALREADY_EXISTS, "algo", ops->base.name, "duplicate name");
        return lifecycle_status;
    }
    if (lifecycle_status == EFW_ERR_FULL) {
        efw_diag_set(EFW_ERR_FULL, "algo", ops->base.name, "pool full");
        return lifecycle_status;
    }
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_execution_guard_init(
        &g_algo_execution_guards[efw_registry_count(&g_algo_registry) - 1u], ops);
    if (lifecycle_status != EFW_OK) {
        (void)efw_registry_remove(&g_algo_registry, ops->base.name);
        return lifecycle_status;
    }
    return EFW_OK;
}

efw_status_t efw_algo_get(const char *name, const efw_algo_ops_t **out_ops) {
    const void *ops;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    efw_status_t s = efw_registry_find(&g_algo_registry, name, &ops);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_algo_ops_t *)ops;
    return EFW_OK;
}

efw_status_t efw_algo_get_handle(const char *name, efw_algo_handle_t *out_handle) {
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_registry_require_task_context(&g_algo_registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_current(&g_algo_registry);
    if (s != EFW_OK) return s;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    return efw_registry_get_handle(&g_algo_registry, name, out_handle);
}

efw_status_t efw_algo_get_by_handle(efw_algo_handle_t handle,
                                    const efw_algo_ops_t **out_ops) {
    const void *object;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_get_by_handle(&g_algo_registry, handle, &object);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_algo_ops_t *)object;
    return EFW_OK;
}

efw_status_t efw_algo_unregister(const char *name) {
    const efw_algo_ops_t *ops;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_task_context(&g_algo_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_require_current(&g_algo_registry);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_registry_find(&g_algo_registry, name,
                                         (const void **)&ops);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    size_t index = algorithm_index_of(ops);
    lifecycle_status = efw_execution_guard_try_acquire(
        &g_algo_execution_guards[index], ops);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = efw_execution_guard_release(
        &g_algo_execution_guards[index], ops);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_dependency_has_dependents(EFW_DEPENDENCY_ALGORITHM, name)) {
        return EFW_ERR_BUSY;
    }
    (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_ALGORITHM, name);
    lifecycle_status = efw_registry_remove(&g_algo_registry, name);
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    /* 末尾填洞后，新占用该下标的算法需要把 execution guard 重新绑定。 */
    if (index < efw_registry_count(&g_algo_registry)) {
        (void)efw_execution_guard_init(
            &g_algo_execution_guards[index],
            (const efw_algo_ops_t *)efw_registry_at(&g_algo_registry, index));
    }
    return EFW_OK;
}

size_t efw_algo_count(void) {
    return efw_registry_require_task_context(&g_algo_registry) == EFW_OK &&
           efw_registry_require_current(&g_algo_registry) == EFW_OK
        ? efw_registry_count(&g_algo_registry) : 0u;
}

void efw_algo_enumerate(efw_algo_enumerate_fn fn, void *user) {
    if (!fn || efw_registry_require_task_context(&g_algo_registry) != EFW_OK ||
        efw_registry_require_current(&g_algo_registry) != EFW_OK) return;
    if (!efw_registry_enumerate_begin(&g_algo_registry)) return;
    size_t count = efw_registry_count(&g_algo_registry);
    for (size_t i = 0; i < count; ++i) {
        if (efw_registry_at(&g_algo_registry, i)) {
            fn((const efw_algo_ops_t *)efw_registry_at(&g_algo_registry, i), user);
        }
    }
    efw_registry_enumerate_end(&g_algo_registry);
}

efw_status_t efw_algo_run(const char *name, const void *in, uint16_t in_size, void *out, uint16_t out_size) {
    /* 这是易用路径：每次运行做一次线性名称查找；高频场景应缓存 ops。 */
    const efw_algo_ops_t *ops;
    efw_status_t s = algorithm_require_run();
    if (s != EFW_OK) return s;
    s = efw_algo_get(name, &ops);
    if (s != EFW_OK) return s;
    return algorithm_run_ops(ops, in, in_size, out, out_size);
}

efw_status_t efw_algo_run_handle(efw_algo_handle_t handle, const void *in,
                                  uint16_t in_size, void *out, uint16_t out_size) {
    const efw_algo_ops_t *ops;
    efw_status_t s = algorithm_require_run();
    if (s != EFW_OK) return s;
    s = efw_algo_get_by_handle(handle, &ops);
    if (s != EFW_OK) return s;
    return algorithm_run_ops(ops, in, in_size, out, out_size);
}

efw_status_t efw_algo_reset_handle(efw_algo_handle_t handle) {
    const efw_algo_ops_t *ops;
    size_t index;
    efw_status_t status;
    efw_status_t release_status;
    efw_lifecycle_state_t state = efw_lifecycle_get_state();

    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    status = efw_registry_require_task_context(&g_algo_registry);
    if (status != EFW_OK) return status;
    status = efw_algo_get_by_handle(handle, &ops);
    if (status != EFW_OK) return status;
    if (!ops->base.reset) return EFW_ERR_INVALID;
    index = algorithm_index_of(ops);
    if (index >= efw_registry_count(&g_algo_registry)) return EFW_ERR_INVALID_HANDLE;
    status = efw_execution_guard_try_acquire(&g_algo_execution_guards[index], ops);
    if (status != EFW_OK) return status;
    status = ops->base.reset(ops->base.ctx);
    release_status = efw_execution_guard_release(&g_algo_execution_guards[index], ops);
    return release_status == EFW_OK ? status : release_status;
}

#endif
