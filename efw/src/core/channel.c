#include <string.h>

#include "efw/core/config.h"
#include "efw/core/channel.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/platform.h"

#if EFW_ENABLE_ASYNC_IO

static bool spsc_channel_is_valid(const efw_spsc_channel_t *channel)
{
    return channel && channel->initialized && channel->buffer &&
           channel->item_size > 0u && channel->capacity > 0u;
}

static void spsc_saturating_increment(_Atomic(uint32_t) *counter)
{
    uint32_t current = atomic_load_explicit(counter, memory_order_relaxed);
    while (current != UINT32_MAX) {
        uint32_t next = current + 1u;
        if (atomic_compare_exchange_weak_explicit(counter, &current, next,
                                                  memory_order_relaxed,
                                                  memory_order_relaxed)) {
            return;
        }
    }
}

static void spsc_update_high_watermark(_Atomic(uint32_t) *counter, uint32_t value)
{
    uint32_t current = atomic_load_explicit(counter, memory_order_relaxed);
    while (value > current &&
           !atomic_compare_exchange_weak_explicit(counter, &current, value,
                                                   memory_order_relaxed,
                                                   memory_order_relaxed)) {
    }
}

static size_t spsc_offset(const efw_spsc_channel_t *channel, uint32_t index)
{
    return (size_t)(index % channel->capacity) * (size_t)channel->item_size;
}

static efw_status_t spsc_require_running(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_RUNNING ? EFW_OK : EFW_ERR_INVALID_STATE;
}

static efw_status_t spsc_require_readable(void)
{
    return efw_lifecycle_get_state() == EFW_LIFECYCLE_RESET
        ? EFW_ERR_NOT_READY
        : EFW_OK;
}

static efw_status_t spsc_require_clearable(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_CONFIGURING || state == EFW_LIFECYCLE_MAINTENANCE
        ? EFW_OK
        : EFW_ERR_INVALID_STATE;
}

static efw_status_t spsc_require_owner(const void *expected, const void *actual)
{
    return expected == actual ? EFW_OK : EFW_ERR_INVALID;
}

static efw_status_t spsc_require_task_context(void)
{
    return efw_platform_is_initialized() && efw_platform_in_isr()
        ? EFW_ERR_INVALID_STATE
        : EFW_OK;
}

efw_status_t efw_spsc_channel_init_owned(efw_spsc_channel_t *channel,
                                         void *buffer,
                                         uint32_t item_size,
                                         uint32_t capacity,
                                         const void *storage_owner,
                                         const void *producer_owner,
                                         const void *consumer_owner)
{
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (spsc_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!channel || !buffer || item_size == 0u || capacity == 0u) {
        return EFW_ERR_INVALID;
    }
    if (capacity > UINT32_MAX / 2u) return EFW_ERR_RANGE;
    if ((size_t)item_size > SIZE_MAX / (size_t)capacity) return EFW_ERR_RANGE;

    channel->buffer = (uint8_t *)buffer;
    channel->item_size = item_size;
    channel->capacity = capacity;
    atomic_init(&channel->head, 0u);
    atomic_init(&channel->tail, 0u);
    channel->head_index = 0u;
    channel->tail_index = 0u;
    atomic_init(&channel->posted_count, 0u);
    atomic_init(&channel->dropped_count, 0u);
    atomic_init(&channel->processed_count, 0u);
    atomic_init(&channel->high_watermark, 0u);
    channel->storage_owner = storage_owner;
    channel->producer_owner = producer_owner;
    channel->consumer_owner = consumer_owner;
    channel->initialized = 0u;
    if (!atomic_is_lock_free(&channel->head) ||
        !atomic_is_lock_free(&channel->tail) ||
        !atomic_is_lock_free(&channel->posted_count) ||
        !atomic_is_lock_free(&channel->dropped_count) ||
        !atomic_is_lock_free(&channel->processed_count) ||
        !atomic_is_lock_free(&channel->high_watermark)) {
        return EFW_ERR_UNSUPPORTED;
    }
    efw_platform_memory_barrier();
    channel->initialized = 1u;
    return EFW_OK;
}

efw_status_t efw_spsc_channel_init(efw_spsc_channel_t *channel,
                                   void *buffer,
                                   uint32_t item_size,
                                   uint32_t capacity)
{
    return efw_spsc_channel_init_owned(channel, buffer, item_size, capacity,
                                        0, 0, 0);
}

efw_status_t efw_spsc_channel_clear(efw_spsc_channel_t *channel)
{
    efw_status_t lifecycle_status = spsc_require_clearable();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (spsc_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!spsc_channel_is_valid(channel)) return EFW_ERR_INVALID;
    atomic_store_explicit(&channel->head, 0u, memory_order_relaxed);
    atomic_store_explicit(&channel->tail, 0u, memory_order_relaxed);
    channel->head_index = 0u;
    channel->tail_index = 0u;
    efw_platform_memory_barrier();
    return EFW_OK;
}

static efw_status_t spsc_push(efw_spsc_channel_t *channel,
                              const void *producer_owner,
                              const void *data,
                              uint32_t data_size,
                              bool require_platform)
{
    uint32_t head;
    uint32_t tail;
    uint32_t next_head;
    uint32_t depth;
    efw_status_t lifecycle_status = spsc_require_running();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!require_platform && spsc_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    if (!spsc_channel_is_valid(channel) || !data) return EFW_ERR_INVALID;
    if (spsc_require_owner(channel->producer_owner, producer_owner) != EFW_OK) {
        return EFW_ERR_INVALID;
    }
    if (data_size != channel->item_size) return EFW_ERR_RANGE;
    if (require_platform && !efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    if (require_platform && !efw_platform_in_isr()) return EFW_ERR_INVALID_STATE;
    if (!require_platform && efw_platform_is_initialized() && efw_platform_in_isr()) {
        return EFW_ERR_INVALID_STATE;
    }

    head = atomic_load_explicit(&channel->head, memory_order_relaxed);
    tail = atomic_load_explicit(&channel->tail, memory_order_acquire);
    if ((uint32_t)(head - tail) >= channel->capacity) {
        spsc_saturating_increment(&channel->dropped_count);
        return EFW_ERR_FULL;
    }

    memcpy(channel->buffer + spsc_offset(channel, channel->head_index),
           data, channel->item_size);
    efw_platform_memory_barrier();
    next_head = head + 1u;
    channel->head_index = channel->head_index + 1u == channel->capacity
        ? 0u : channel->head_index + 1u;
    atomic_store_explicit(&channel->head, next_head, memory_order_release);
    spsc_saturating_increment(&channel->posted_count);
    depth = next_head - tail;
    spsc_update_high_watermark(&channel->high_watermark, depth);
    return EFW_OK;
}

efw_status_t efw_spsc_channel_push(efw_spsc_channel_t *channel,
                                   const void *data,
                                   uint32_t data_size)
{
    return spsc_push(channel, 0, data, data_size, false);
}

efw_status_t efw_spsc_channel_push_owned(efw_spsc_channel_t *channel,
                                         const void *producer_owner,
                                         const void *data,
                                         uint32_t data_size)
{
    return spsc_push(channel, producer_owner, data, data_size, false);
}

efw_status_t efw_spsc_channel_push_isr(efw_spsc_channel_t *channel,
                                       const void *data,
                                       uint32_t data_size)
{
    return spsc_push(channel, 0, data, data_size, true);
}

efw_status_t efw_spsc_channel_push_isr_owned(efw_spsc_channel_t *channel,
                                             const void *producer_owner,
                                             const void *data,
                                             uint32_t data_size)
{
    return spsc_push(channel, producer_owner, data, data_size, true);
}

efw_status_t efw_spsc_channel_pop_owned(efw_spsc_channel_t *channel,
                                        const void *consumer_owner,
                                        void *out_data,
                                        uint32_t out_size)
{
    uint32_t tail;
    uint32_t head;
    efw_status_t lifecycle_status = spsc_require_running();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (spsc_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!spsc_channel_is_valid(channel) || !out_data) return EFW_ERR_INVALID;
    if (spsc_require_owner(channel->consumer_owner, consumer_owner) != EFW_OK) {
        return EFW_ERR_INVALID;
    }
    if (out_size < channel->item_size) return EFW_ERR_RANGE;

    tail = atomic_load_explicit(&channel->tail, memory_order_relaxed);
    head = atomic_load_explicit(&channel->head, memory_order_acquire);
    if (tail == head) return EFW_ERR_NOT_FOUND;

    memcpy(out_data, channel->buffer + spsc_offset(channel, channel->tail_index),
           channel->item_size);
    efw_platform_memory_barrier();
    channel->tail_index = channel->tail_index + 1u == channel->capacity
        ? 0u : channel->tail_index + 1u;
    atomic_store_explicit(&channel->tail, tail + 1u, memory_order_release);
    spsc_saturating_increment(&channel->processed_count);
    return EFW_OK;
}

efw_status_t efw_spsc_channel_pop(efw_spsc_channel_t *channel,
                                  void *out_data,
                                  uint32_t out_size)
{
    return efw_spsc_channel_pop_owned(channel, 0, out_data, out_size);
}

uint32_t efw_spsc_channel_count(const efw_spsc_channel_t *channel)
{
    uint32_t head;
    uint32_t tail;
    uint32_t count;
    if (spsc_require_readable() != EFW_OK) return 0u;
    if (spsc_require_task_context() != EFW_OK) return 0u;
    if (!spsc_channel_is_valid(channel)) return 0u;
    head = atomic_load_explicit(&channel->head, memory_order_acquire);
    tail = atomic_load_explicit(&channel->tail, memory_order_acquire);
    count = head - tail;
    return count > channel->capacity ? channel->capacity : count;
}

efw_status_t efw_spsc_channel_get_stats(const efw_spsc_channel_t *channel,
                                        efw_spsc_channel_stats_t *out_stats)
{
    if (spsc_require_readable() != EFW_OK) return EFW_ERR_NOT_READY;
    if (spsc_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!out_stats) return EFW_ERR_INVALID;
    if (!spsc_channel_is_valid(channel)) return EFW_ERR_INVALID;
    out_stats->posted_count = atomic_load_explicit(&channel->posted_count,
                                                   memory_order_relaxed);
    out_stats->dropped_count = atomic_load_explicit(&channel->dropped_count,
                                                    memory_order_relaxed);
    out_stats->processed_count = atomic_load_explicit(&channel->processed_count,
                                                      memory_order_relaxed);
    out_stats->high_watermark = atomic_load_explicit(&channel->high_watermark,
                                                     memory_order_relaxed);
    return EFW_OK;
}

#endif /* EFW_ENABLE_ASYNC_IO */
