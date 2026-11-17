#ifndef EFW_HANDLE_H
#define EFW_HANDLE_H

#include "efw/core/common.h"
#include "efw/core/lifecycle.h"

/* The layout is private to the implementation; zero is always invalid. */
#define EFW_HANDLE_INDEX_BITS 12u
#define EFW_HANDLE_GENERATION_BITS 12u
#define EFW_HANDLE_INDEX_MASK ((uint32_t)((1u << EFW_HANDLE_INDEX_BITS) - 1u))
#define EFW_HANDLE_GENERATION_MASK ((uint32_t)((1u << EFW_HANDLE_GENERATION_BITS) - 1u))
#define EFW_HANDLE_TAG_SHIFT 24u
#define EFW_HANDLE_GENERATION_SHIFT EFW_HANDLE_INDEX_BITS

typedef uint32_t efw_handle_t;

/** @brief Registry tags prevent a handle from being used with another registry. */
typedef enum {
    EFW_HANDLE_TAG_HAL = 1,
    EFW_HANDLE_TAG_COMM,
    EFW_HANDLE_TAG_SENSOR,
    EFW_HANDLE_TAG_ACTUATOR,
    EFW_HANDLE_TAG_ALGORITHM,
    EFW_HANDLE_TAG_SCHEDULER,
    EFW_HANDLE_TAG_MODULE,
    EFW_HANDLE_TAG_STATE_MACHINE
} efw_handle_tag_t;

typedef struct {
    const void *object;
    uint16_t generation;
    uint8_t active;
    uint8_t retired;
} efw_handle_slot_t;

typedef struct {
    efw_handle_slot_t *slots;
    size_t capacity;
    uint8_t tag;
    uint32_t epoch;
    uint16_t generation_seed;
    uint8_t initialized;
} efw_handle_registry_t;

/**
 * @brief Return whether a handle registry belongs to the current lifecycle.
 *
 * Registry objects should be zero-initialized before their first use. Slot
 * storage itself does not need to be initialized; the first registry init
 * assigns a fresh generation without reading old slot bytes. Reinitializing
 * the same registry advances slot generations, including across lifecycle
 * epochs, so old numeric handles cannot become valid again after reset.
 */
static inline bool efw_handle_registry_is_current(const efw_handle_registry_t *registry)
{
    return registry && registry->initialized &&
           registry->generation_seed != 0u &&
           registry->epoch == efw_lifecycle_get_epoch();
}

static inline size_t efw_handle_registry_capacity(const efw_handle_registry_t *registry)
{
    if (!efw_handle_registry_is_current(registry)) return 0u;
    return registry->capacity < (size_t)EFW_HANDLE_INDEX_MASK ?
        registry->capacity : (size_t)EFW_HANDLE_INDEX_MASK;
}

static inline uint16_t efw_handle_next_generation(uint16_t generation)
{
    uint16_t next = (uint16_t)((generation + 1u) & EFW_HANDLE_GENERATION_MASK);
    return next == 0u ? 1u : next;
}

static inline efw_handle_t efw_handle_encode(uint8_t tag, size_t index, uint16_t generation)
{
    return ((uint32_t)tag << EFW_HANDLE_TAG_SHIFT) |
           (((uint32_t)generation & EFW_HANDLE_GENERATION_MASK) << EFW_HANDLE_GENERATION_SHIFT) |
           ((uint32_t)index + 1u);
}

/** @brief Reset static handle metadata and invalidate all previous handles. */
static inline efw_status_t efw_handle_registry_init(efw_handle_registry_t *registry,
                                                     efw_handle_slot_t *slots,
                                                     size_t capacity,
                                                     efw_handle_tag_t tag)
{
    bool was_initialized;
    bool preserve_generation;
    uint16_t generation_seed;
    uint32_t epoch;
    if (!registry || !slots || capacity == 0u || tag == 0u) return EFW_ERR_INVALID;
    if (capacity > (size_t)EFW_HANDLE_INDEX_MASK) return EFW_ERR_RANGE;
    epoch = efw_lifecycle_get_epoch();
    was_initialized = registry->initialized != 0u;
    preserve_generation = was_initialized && registry->slots == slots &&
                          registry->capacity == capacity && registry->tag == (uint8_t)tag &&
                          registry->generation_seed != 0u;
    if (was_initialized) {
        if (!preserve_generation &&
            registry->generation_seed == EFW_HANDLE_GENERATION_MASK) {
            /* A different backing store cannot safely reuse a wrapped seed. */
            return EFW_ERR_FULL;
        }
        generation_seed = preserve_generation ? registry->generation_seed :
            efw_handle_next_generation(registry->generation_seed);
    } else {
        generation_seed = 1u;
    }
    registry->slots = slots;
    registry->capacity = capacity;
    registry->tag = (uint8_t)tag;
    for (size_t i = 0; i < capacity; ++i) {
        slots[i].object = 0;
        if (!preserve_generation) {
            slots[i].generation = generation_seed;
            slots[i].retired = 0u;
        } else if (slots[i].retired || slots[i].generation == EFW_HANDLE_GENERATION_MASK) {
            /* Never wrap a generation back to a value an old handle could use. */
            slots[i].generation = EFW_HANDLE_GENERATION_MASK;
            slots[i].retired = 1u;
        } else {
            slots[i].generation = efw_handle_next_generation(slots[i].generation);
            slots[i].retired = 0u;
        }
        slots[i].active = 0u;
    }
    registry->generation_seed = generation_seed;
    registry->epoch = epoch;
    registry->initialized = 1u;
    return EFW_OK;
}

/** @brief Attach an object to a stable static handle slot. */
static inline efw_status_t efw_handle_registry_attach(efw_handle_registry_t *registry,
                                                       const void *object)
{
    size_t capacity;
    if (!registry || !object) return EFW_ERR_INVALID;
    if (!efw_handle_registry_is_current(registry)) return EFW_ERR_NOT_READY;
    capacity = efw_handle_registry_capacity(registry);
    for (size_t i = 0; i < capacity; ++i) {
        if (registry->slots[i].active && registry->slots[i].object == object) {
            return EFW_OK;
        }
    }
    for (size_t i = 0; i < capacity; ++i) {
        if (!registry->slots[i].active && !registry->slots[i].retired) {
            registry->slots[i].object = object;
            registry->slots[i].active = 1u;
            return EFW_OK;
        }
    }
    return EFW_ERR_FULL;
}

/** @brief Detach an object and advance its generation. */
static inline efw_status_t efw_handle_registry_detach(efw_handle_registry_t *registry,
                                                       const void *object)
{
    size_t capacity;
    if (!registry || !object) return EFW_ERR_INVALID;
    if (!efw_handle_registry_is_current(registry)) return EFW_ERR_NOT_READY;
    capacity = efw_handle_registry_capacity(registry);
    for (size_t i = 0; i < capacity; ++i) {
        if (registry->slots[i].active && registry->slots[i].object == object) {
            registry->slots[i].object = 0;
            if (registry->slots[i].generation == EFW_HANDLE_GENERATION_MASK) {
                registry->slots[i].retired = 1u;
            } else {
                registry->slots[i].generation =
                    efw_handle_next_generation(registry->slots[i].generation);
            }
            registry->slots[i].active = 0u;
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

/** @brief Resolve an object pointer to its numeric handle without string lookup. */
static inline efw_status_t efw_handle_registry_get(const efw_handle_registry_t *registry,
                                                   const void *object,
                                                   efw_handle_t *out_handle)
{
    size_t capacity;
    if (!registry || !object || !out_handle) return EFW_ERR_INVALID;
    if (!efw_handle_registry_is_current(registry)) return EFW_ERR_NOT_READY;
    *out_handle = 0u;
    capacity = efw_handle_registry_capacity(registry);
    for (size_t i = 0; i < capacity; ++i) {
        if (registry->slots[i].active && registry->slots[i].object == object) {
            *out_handle = efw_handle_encode(registry->tag, i, registry->slots[i].generation);
            return EFW_OK;
        }
    }
    return EFW_ERR_UNSUPPORTED;
}

/** @brief Find the active slot index for an object; false when not attached. */
static inline bool efw_handle_registry_find_index(const efw_handle_registry_t *registry,
                                                  const void *object,
                                                  size_t *out_index)
{
    size_t capacity;
    if (!registry || !object || !out_index) return false;
    if (!efw_handle_registry_is_current(registry)) return false;
    capacity = efw_handle_registry_capacity(registry);
    for (size_t i = 0; i < capacity; ++i) {
        if (registry->slots[i].active && registry->slots[i].object == object) {
            *out_index = i;
            return true;
        }
    }
    return false;
}

/**
 * @brief Resolve and validate a numeric handle, also returning its slot index.
 *
 * The index is the handle-slot index, not the (fill-hole) registry pool index.
 * It is stable until the object is detached, which lets layers such as the
 * algorithm registry keep one execution guard per handle slot without a
 * linear search on the run path.
 */
static inline efw_status_t efw_handle_registry_resolve_index(
    const efw_handle_registry_t *registry,
    efw_handle_t handle,
    const void **out_object,
    size_t *out_index)
{
    uint32_t encoded_index;
    uint32_t encoded_generation;
    size_t index;
    if (!registry || !out_object) return EFW_ERR_INVALID;
    *out_object = 0;
    if (!efw_handle_registry_is_current(registry)) return EFW_ERR_INVALID_HANDLE;
    if (handle == 0u || (uint8_t)(handle >> EFW_HANDLE_TAG_SHIFT) != registry->tag) {
        return EFW_ERR_INVALID_HANDLE;
    }
    encoded_index = handle & EFW_HANDLE_INDEX_MASK;
    encoded_generation = (handle >> EFW_HANDLE_GENERATION_SHIFT) & EFW_HANDLE_GENERATION_MASK;
    if (encoded_index == 0u || encoded_generation == 0u) return EFW_ERR_INVALID_HANDLE;
    index = (size_t)(encoded_index - 1u);
    if (index >= efw_handle_registry_capacity(registry)) return EFW_ERR_INVALID_HANDLE;
    if (!registry->slots[index].active ||
        registry->slots[index].generation != encoded_generation) {
        return EFW_ERR_INVALID_HANDLE;
    }
    *out_object = registry->slots[index].object;
    if (out_index) *out_index = index;
    return EFW_OK;
}

/** @brief Resolve and validate a numeric handle. */
static inline efw_status_t efw_handle_registry_resolve(const efw_handle_registry_t *registry,
                                                        efw_handle_t handle,
                                                        const void **out_object)
{
    return efw_handle_registry_resolve_index(registry, handle, out_object, 0);
}

#endif
