#include "internal/registry.h"

#include "efw/platform/platform.h"

void efw_registry_configure(efw_registry_t *registry,
                            efw_registry_entry_t *entries,
                            const void **pool, size_t capacity,
                            efw_handle_slot_t *handle_slots, size_t handle_capacity,
                            _Atomic(uint8_t) *enumerating, uint32_t handle_tag)
{
    registry->entries = entries;
    registry->pool = pool;
    registry->capacity = capacity;
    registry->count = 0u;
    registry->handle_slots = handle_slots;
    registry->handle_capacity = handle_capacity;
    registry->enumerating = enumerating;
    registry->handle_tag = handle_tag;
}

efw_status_t efw_registry_reset(efw_registry_t *registry)
{
    registry->count = 0u;
    atomic_store_explicit(registry->enumerating, 0u, memory_order_release);
    return efw_handle_registry_init(&registry->handles, registry->handle_slots,
                                    registry->handle_capacity, registry->handle_tag);
}

efw_status_t efw_registry_require_task_context(const efw_registry_t *registry)
{
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    return atomic_load_explicit(registry->enumerating, memory_order_acquire) != 0u
        ? EFW_ERR_BUSY : EFW_OK;
}

efw_status_t efw_registry_require_current(const efw_registry_t *registry)
{
    return efw_handle_registry_is_current(&registry->handles)
        ? EFW_OK : EFW_ERR_NOT_READY;
}

efw_status_t efw_registry_require_resettable(const efw_registry_t *registry)
{
    if (efw_handle_registry_is_current(&registry->handles) && registry->count != 0u) {
        return EFW_ERR_BUSY;
    }
    return EFW_OK;
}

efw_status_t efw_registry_add(efw_registry_t *registry, const char *name,
                              uint32_t kind, const void *ops)
{
    efw_status_t s;
    if (!ops || !efw_name_valid(name)) return EFW_ERR_INVALID;
    s = efw_registry_require_current(registry);
    if (s != EFW_OK) return s;
    for (size_t i = 0; i < registry->count; ++i) {
        if (efw_name_eq(registry->entries[i].name, name)) return EFW_ERR_ALREADY_EXISTS;
        /* The handle registry tracks one slot per object pointer.  Allowing
         * the same ops under two names would share that slot and make
         * unregistering either name invalidate both. */
        if (registry->pool[i] == ops) return EFW_ERR_ALREADY_EXISTS;
    }
    if (registry->count >= registry->capacity) return EFW_ERR_FULL;
    s = efw_handle_registry_attach(&registry->handles, ops);
    if (s != EFW_OK) return s;
    registry->entries[registry->count].name = name;
    registry->entries[registry->count].kind = kind;
    registry->pool[registry->count] = ops;
    ++registry->count;
    return EFW_OK;
}

efw_status_t efw_registry_find(const efw_registry_t *registry, const char *name,
                               const void **out_ops)
{
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    s = efw_registry_require_task_context(registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_current(registry);
    if (s != EFW_OK) return s;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    for (size_t i = 0; i < registry->count; ++i) {
        if (efw_name_eq(registry->entries[i].name, name)) {
            *out_ops = registry->pool[i];
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_registry_get_handle(const efw_registry_t *registry, const char *name,
                                     efw_handle_t *out_handle)
{
    const void *ops;
    efw_status_t s;
    if (!out_handle) return EFW_ERR_INVALID;
    *out_handle = 0u;
    s = efw_registry_require_task_context(registry);
    if (s != EFW_OK) return s;
    s = efw_registry_require_current(registry);
    if (s != EFW_OK) return s;
    s = efw_registry_find(registry, name, &ops);
    if (s != EFW_OK) return s;
    return efw_handle_registry_get(&registry->handles, ops, out_handle);
}

efw_status_t efw_registry_get_by_handle(const efw_registry_t *registry, efw_handle_t handle,
                                        const void **out_ops)
{
    return efw_registry_get_by_handle_ex(registry, handle, out_ops, 0);
}

efw_status_t efw_registry_get_by_handle_ex(const efw_registry_t *registry,
                                           efw_handle_t handle,
                                           const void **out_ops,
                                           size_t *out_index)
{
    efw_status_t s;
    if (!out_ops) return EFW_ERR_INVALID;
    *out_ops = 0;
    if (out_index) *out_index = 0u;
    s = efw_registry_require_task_context(registry);
    if (s != EFW_OK) return s;
    return efw_handle_registry_resolve_index(&registry->handles, handle, out_ops,
                                             out_index);
}

efw_status_t efw_registry_remove(efw_registry_t *registry, const char *name)
{
    efw_status_t s;
    if (!efw_name_valid(name)) return EFW_ERR_INVALID;
    s = efw_registry_require_current(registry);
    if (s != EFW_OK) return s;
    for (size_t i = 0; i < registry->count; ++i) {
        if (efw_name_eq(registry->entries[i].name, name)) {
            (void)efw_handle_registry_detach(&registry->handles, registry->pool[i]);
            --registry->count;
            if (i != registry->count) {
                registry->entries[i] = registry->entries[registry->count];
                registry->pool[i] = registry->pool[registry->count];
            }
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

size_t efw_registry_count(const efw_registry_t *registry)
{
    return registry->count;
}

size_t efw_registry_count_kind(const efw_registry_t *registry, uint32_t kind)
{
    size_t n = 0u;
    for (size_t i = 0; i < registry->count; ++i) {
        if (registry->entries[i].kind == kind) ++n;
    }
    return n;
}

const void *efw_registry_at(const efw_registry_t *registry, size_t index)
{
    return registry->pool[index];
}

bool efw_registry_enumerate_begin(const efw_registry_t *registry)
{
    uint8_t expected = 0u;
    return atomic_compare_exchange_strong_explicit(
        registry->enumerating, &expected, 1u,
        memory_order_acq_rel, memory_order_acquire);
}

void efw_registry_enumerate_end(efw_registry_t *registry)
{
    atomic_store_explicit(registry->enumerating, 0u, memory_order_release);
}
