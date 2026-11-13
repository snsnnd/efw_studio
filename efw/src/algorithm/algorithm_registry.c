#include <string.h>
#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/diagnostic.h"
#include "efw/core/lifecycle.h"
#include "efw/core/registry.h"
#include "efw/algorithm/registry.h"
#include "efw/platform/platform.h"
#include <stdatomic.h>

#if EFW_ENABLE_ALGORITHM

static const efw_algo_ops_t *g_algo_default_pool[EFW_MAX_ALGOS];
static const efw_algo_ops_t **g_algos = g_algo_default_pool;
static size_t g_algo_cap = EFW_MAX_ALGOS;
static size_t g_algo_n;
static efw_handle_slot_t g_algo_handle_slots[EFW_MAX_ALGOS];
static efw_handle_registry_t g_algo_handles;
static efw_execution_guard_t g_algo_execution_guards[EFW_MAX_ALGOS];
static _Atomic(uint8_t) g_algo_enumerating;

static efw_status_t algorithm_registry_require_task_context(void)
{
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    return atomic_load_explicit(&g_algo_enumerating, memory_order_acquire) != 0u
        ? EFW_ERR_BUSY : EFW_OK;
}

static efw_status_t algorithm_registry_require_current(void)
{
    return efw_handle_registry_is_current(&g_algo_handles)
        ? EFW_OK : EFW_ERR_NOT_READY;
}

static efw_status_t algorithm_require_run(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (algorithm_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    return state == EFW_LIFECYCLE_SAFE_STOP ? EFW_ERR_INVALID_STATE : EFW_OK;
}

static efw_status_t algorithm_registry_require_resettable(void)
{
    if (efw_handle_registry_is_current(&g_algo_handles) && g_algo_n != 0u) {
        return EFW_ERR_BUSY;
    }
    return EFW_OK;
}

static size_t algorithm_index_of(const efw_algo_ops_t *ops)
{
    for (size_t i = 0u; i < g_algo_n; ++i) {
        if (g_algos[i] == ops) return i;
    }
    return g_algo_cap;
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
    if (index >= g_algo_n) return EFW_ERR_INVALID_HANDLE;
    status = efw_execution_guard_try_acquire(&g_algo_execution_guards[index], ops);
    if (status != EFW_OK) return status;
    status = ops->run(ops->ctx, in, in_size, out, out_size);
    release_status = efw_execution_guard_release(&g_algo_execution_guards[index], ops);
    return release_status == EFW_OK ? status : release_status;
}

/* 算法注册表只管理算法入口和 ctx，不解释 in/out 的具体数据类型。 */
efw_status_t efw_algo_registry_init(void) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = algorithm_registry_require_task_context();
    if (s != EFW_OK) return s;
    s = algorithm_registry_require_resettable();
    if (s != EFW_OK) return s;
    g_algos = g_algo_default_pool; g_algo_cap = EFW_MAX_ALGOS; g_algo_n = 0;
    atomic_store_explicit(&g_algo_enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&g_algo_handles, g_algo_handle_slots,
                                    EFW_MAX_ALGOS, EFW_HANDLE_TAG_ALGORITHM);
}
efw_status_t efw_algo_registry_init_pool(const efw_algo_ops_t **pool, size_t capacity) {
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = algorithm_registry_require_task_context();
    if (s != EFW_OK) return s;
    if (!pool || capacity == 0) { efw_diag_set(EFW_ERR_INVALID, "algo", 0, "invalid pool"); return EFW_ERR_INVALID; }
    if (capacity > EFW_MAX_ALGOS) return EFW_ERR_RANGE;
    s = algorithm_registry_require_resettable();
    if (s != EFW_OK) return s;
    g_algos = pool; g_algo_cap = capacity; g_algo_n = 0;
    atomic_store_explicit(&g_algo_enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&g_algo_handles, g_algo_handle_slots,
                                    EFW_MAX_ALGOS, EFW_HANDLE_TAG_ALGORITHM);
}

efw_status_t efw_algo_register(const efw_algo_ops_t *ops) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = algorithm_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = algorithm_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!ops || !efw_name_valid(ops->name) || !ops->run ||
        (uint32_t)ops->type > (uint32_t)EFW_ALGO_CUSTOM) {
        efw_diag_set(EFW_ERR_INVALID, "algo", 0, "invalid ops");
        return EFW_ERR_INVALID;
    }
    for (size_t i = 0; i < g_algo_n; ++i)
        if (efw_name_eq(g_algos[i]->name, ops->name))
            { efw_diag_set(EFW_ERR_ALREADY_EXISTS, "algo", ops->name, "duplicate name"); return EFW_ERR_ALREADY_EXISTS; }
    if (g_algo_n >= g_algo_cap) { efw_diag_set(EFW_ERR_FULL, "algo", ops->name, "pool full"); return EFW_ERR_FULL; }
    efw_status_t handle_status = efw_handle_registry_attach(&g_algo_handles, ops);
    if (handle_status != EFW_OK) return handle_status;
    handle_status = efw_execution_guard_init(&g_algo_execution_guards[g_algo_n], ops);
    if (handle_status != EFW_OK) {
        (void)efw_handle_registry_detach(&g_algo_handles, ops);
        return handle_status;
    }
    g_algos[g_algo_n++] = ops;
    return EFW_OK;
}

efw_status_t efw_algo_get(const char *name, const efw_algo_ops_t **out_ops) {
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (algorithm_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (algorithm_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_algo_n; ++i)
        if (efw_name_eq(g_algos[i]->name, name)) {
            *out_ops = g_algos[i];
            return EFW_OK;
        }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_algo_get_handle(const char *name, efw_algo_handle_t *out_handle) {
    const efw_algo_ops_t *ops;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    if (algorithm_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    if (algorithm_registry_require_current() != EFW_OK) return EFW_ERR_NOT_READY;
    s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    s = efw_algo_get(name, &ops);
    if (s != EFW_OK) return s;
    return efw_handle_registry_get(&g_algo_handles, ops, out_handle);
}

efw_status_t efw_algo_get_by_handle(efw_algo_handle_t handle,
                                    const efw_algo_ops_t **out_ops) {
    const void *object;
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (algorithm_registry_require_task_context() != EFW_OK) {
        return efw_platform_require_task_context() != EFW_OK
            ? EFW_ERR_INVALID_STATE : EFW_ERR_BUSY;
    }
    s = efw_handle_registry_resolve(&g_algo_handles, handle, &object);
    if (s != EFW_OK) return s;
    *out_ops = (const efw_algo_ops_t *)object;
    return EFW_OK;
}

efw_status_t efw_algo_unregister(const char *name) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = algorithm_registry_require_task_context();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    lifecycle_status = algorithm_registry_require_current();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_algo_n; ++i) {
        if (efw_name_eq(g_algos[i]->name, name)) {
            lifecycle_status = efw_execution_guard_try_acquire(
                &g_algo_execution_guards[i], g_algos[i]);
            if (lifecycle_status != EFW_OK) return lifecycle_status;
            lifecycle_status = efw_execution_guard_release(
                &g_algo_execution_guards[i], g_algos[i]);
            if (lifecycle_status != EFW_OK) return lifecycle_status;
            if (efw_dependency_has_dependents(EFW_DEPENDENCY_ALGORITHM, name)) {
                return EFW_ERR_BUSY;
            }
            (void)efw_dependency_remove_for_dependent(EFW_DEPENDENCY_ALGORITHM, name);
            (void)efw_handle_registry_detach(&g_algo_handles, g_algos[i]);
            g_algo_n--;
            if (i != g_algo_n) {
                g_algos[i] = g_algos[g_algo_n];
                (void)efw_execution_guard_init(&g_algo_execution_guards[i], g_algos[i]);
            }
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

size_t efw_algo_count(void) {
    return algorithm_registry_require_task_context() == EFW_OK &&
           algorithm_registry_require_current() == EFW_OK ? g_algo_n : 0u;
}

void efw_algo_enumerate(efw_algo_enumerate_fn fn, void *user) {
    uint8_t expected = 0u;
    if (!fn || algorithm_registry_require_task_context() != EFW_OK ||
        algorithm_registry_require_current() != EFW_OK) return;
    if (!atomic_compare_exchange_strong_explicit(
            &g_algo_enumerating, &expected, 1u,
            memory_order_acq_rel, memory_order_acquire)) return;
    for (size_t i = 0; i < g_algo_n; ++i) {
        if (g_algos[i]) fn(g_algos[i], user);
    }
    atomic_store_explicit(&g_algo_enumerating, 0u, memory_order_release);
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

#endif
