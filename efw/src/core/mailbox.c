#include <string.h>

#include "efw/core/config.h"
#include "efw/core/mailbox.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/platform.h"

#if EFW_ENABLE_ASYNC_IO

static bool mailbox_is_valid(const efw_mailbox_t *mailbox)
{
    return mailbox && mailbox->initialized && mailbox->buffer && mailbox->item_size > 0u;
}

static uint32_t next_sequence(uint32_t sequence)
{
    ++sequence;
    return sequence == 0u ? 1u : sequence;
}

static uint32_t saturating_increment(uint32_t value)
{
    return value == UINT32_MAX ? UINT32_MAX : value + 1u;
}

static uint32_t sequence_distance(uint32_t previous, uint32_t current)
{
    if (current >= previous) return current - previous;
    return (UINT32_MAX - previous) + current;
}

static efw_status_t mailbox_require_running(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_RUNNING ? EFW_OK : EFW_ERR_INVALID_STATE;
}

static efw_status_t mailbox_require_readable(void)
{
    return efw_lifecycle_get_state() == EFW_LIFECYCLE_RESET
        ? EFW_ERR_NOT_READY
        : EFW_OK;
}

static efw_status_t mailbox_require_clearable(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_CONFIGURING || state == EFW_LIFECYCLE_MAINTENANCE
        ? EFW_OK
        : EFW_ERR_INVALID_STATE;
}

static efw_status_t mailbox_require_owner(const void *expected, const void *actual)
{
    return expected == actual ? EFW_OK : EFW_ERR_INVALID;
}

static efw_status_t mailbox_require_task_context(void)
{
    return efw_platform_is_initialized() && efw_platform_in_isr()
        ? EFW_ERR_INVALID_STATE
        : EFW_OK;
}

efw_status_t efw_mailbox_init_owned(efw_mailbox_t *mailbox,
                                    void *buffer,
                                    uint16_t item_size,
                                    const void *storage_owner,
                                    const void *publisher_owner)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (mailbox_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!mailbox || !buffer || item_size == 0u) return EFW_ERR_INVALID;

    critical_state = efw_platform_critical_enter();
    mailbox->initialized = 0u;
    mailbox->buffer = (uint8_t *)buffer;
    mailbox->item_size = item_size;
    mailbox->sequence = 0u;
    mailbox->timestamp_ms = 0u;
    mailbox->overwrite_count = 0u;
    mailbox->has_value = 0u;
    mailbox->storage_owner = storage_owner;
    mailbox->publisher_owner = publisher_owner;
    efw_platform_memory_barrier();
    mailbox->initialized = 1u;
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_mailbox_init(efw_mailbox_t *mailbox, void *buffer, uint16_t item_size)
{
    return efw_mailbox_init_owned(mailbox, buffer, item_size, 0, 0);
}

efw_status_t efw_mailbox_clear(efw_mailbox_t *mailbox)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t lifecycle_status = mailbox_require_clearable();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (mailbox_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!mailbox_is_valid(mailbox)) return EFW_ERR_INVALID;

    critical_state = efw_platform_critical_enter();
    mailbox->has_value = 0u;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

static efw_status_t mailbox_publish(efw_mailbox_t *mailbox,
                                    const void *publisher_owner,
                                    const void *data,
                                    uint16_t data_size,
                                    uint32_t timestamp_ms,
                                    bool require_platform)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t lifecycle_status = mailbox_require_running();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!mailbox_is_valid(mailbox) || !data) return EFW_ERR_INVALID;
    if (mailbox_require_owner(mailbox->publisher_owner, publisher_owner) != EFW_OK) {
        return EFW_ERR_INVALID;
    }
    if (data_size != mailbox->item_size) return EFW_ERR_RANGE;
    if (require_platform && !efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    if (require_platform && !efw_platform_in_isr()) return EFW_ERR_INVALID_STATE;
    if (!require_platform && efw_platform_is_initialized() && efw_platform_in_isr()) {
        return EFW_ERR_INVALID_STATE;
    }

    critical_state = efw_platform_critical_enter();
    if (mailbox->has_value) {
        mailbox->overwrite_count = saturating_increment(mailbox->overwrite_count);
    }
    memcpy(mailbox->buffer, data, mailbox->item_size);
    mailbox->timestamp_ms = timestamp_ms;
    mailbox->sequence = next_sequence(mailbox->sequence);
    efw_platform_memory_barrier();
    mailbox->has_value = 1u;
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_mailbox_publish(efw_mailbox_t *mailbox,
                                 const void *data,
                                 uint16_t data_size,
                                 uint32_t timestamp_ms)
{
    return mailbox_publish(mailbox, 0, data, data_size, timestamp_ms, false);
}

efw_status_t efw_mailbox_publish_owned(efw_mailbox_t *mailbox,
                                       const void *publisher_owner,
                                       const void *data,
                                       uint16_t data_size,
                                       uint32_t timestamp_ms)
{
    return mailbox_publish(mailbox, publisher_owner, data, data_size,
                           timestamp_ms, false);
}

efw_status_t efw_mailbox_publish_isr(efw_mailbox_t *mailbox,
                                     const void *data,
                                     uint16_t data_size,
                                     uint32_t timestamp_ms)
{
    return mailbox_publish(mailbox, 0, data, data_size, timestamp_ms, true);
}

efw_status_t efw_mailbox_publish_isr_owned(efw_mailbox_t *mailbox,
                                           const void *publisher_owner,
                                           const void *data,
                                           uint16_t data_size,
                                           uint32_t timestamp_ms)
{
    return mailbox_publish(mailbox, publisher_owner, data, data_size,
                           timestamp_ms, true);
}

efw_status_t efw_mailbox_read(const efw_mailbox_t *mailbox,
                              void *out_data,
                              uint16_t out_size,
                              uint32_t *out_sequence,
                              uint32_t *out_timestamp_ms,
                              uint32_t *out_overwrite_count)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t lifecycle_status = mailbox_require_readable();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (mailbox_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!mailbox_is_valid(mailbox) || !out_data) return EFW_ERR_INVALID;
    if (out_size < mailbox->item_size) return EFW_ERR_RANGE;
    if (out_sequence) *out_sequence = 0u;
    if (out_timestamp_ms) *out_timestamp_ms = 0u;
    if (out_overwrite_count) *out_overwrite_count = 0u;

    critical_state = efw_platform_critical_enter();
    if (!mailbox->has_value) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_NOT_FOUND;
    }
    memcpy(out_data, mailbox->buffer, mailbox->item_size);
    if (out_sequence) *out_sequence = mailbox->sequence;
    if (out_timestamp_ms) *out_timestamp_ms = mailbox->timestamp_ms;
    if (out_overwrite_count) *out_overwrite_count = mailbox->overwrite_count;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_mailbox_reader_init_owned(efw_mailbox_reader_t *reader,
                                           const void *consumer_owner)
{
    efw_status_t lifecycle_status = mailbox_require_clearable();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (mailbox_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!reader) return EFW_ERR_INVALID;
    reader->initialized = 0u;
    reader->last_sequence = 0u;
    reader->missed_updates = 0u;
    reader->consumer_owner = consumer_owner;
    efw_platform_memory_barrier();
    reader->initialized = 1u;
    return EFW_OK;
}

efw_status_t efw_mailbox_reader_init(efw_mailbox_reader_t *reader)
{
    return efw_mailbox_reader_init_owned(reader, 0);
}

efw_status_t efw_mailbox_read_new_owned(const efw_mailbox_t *mailbox,
                                        efw_mailbox_reader_t *reader,
                                        const void *consumer_owner,
                                        void *out_data,
                                        uint16_t out_size,
                                        uint32_t *out_timestamp_ms)
{
    efw_platform_critical_state_t critical_state;
    uint32_t current_sequence;
    uint32_t distance;
    efw_status_t lifecycle_status = mailbox_require_readable();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (mailbox_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!mailbox_is_valid(mailbox) || !reader || !reader->initialized || !out_data) {
        return EFW_ERR_INVALID;
    }
    if (mailbox_require_owner(reader->consumer_owner, consumer_owner) != EFW_OK) {
        return EFW_ERR_INVALID;
    }
    if (out_size < mailbox->item_size) return EFW_ERR_RANGE;
    if (out_timestamp_ms) *out_timestamp_ms = 0u;

    critical_state = efw_platform_critical_enter();
    if (!mailbox->has_value) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_NOT_FOUND;
    }
    current_sequence = mailbox->sequence;
    if (current_sequence == reader->last_sequence) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_NOT_READY;
    }
    if (reader->last_sequence != 0u) {
        distance = sequence_distance(reader->last_sequence, current_sequence);
        if (distance > 1u) {
            uint32_t missed = distance - 1u;
            reader->missed_updates = missed > UINT32_MAX - reader->missed_updates
                ? UINT32_MAX
                : reader->missed_updates + missed;
        }
    }
    memcpy(out_data, mailbox->buffer, mailbox->item_size);
    reader->last_sequence = current_sequence;
    if (out_timestamp_ms) *out_timestamp_ms = mailbox->timestamp_ms;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_mailbox_read_new(const efw_mailbox_t *mailbox,
                                  efw_mailbox_reader_t *reader,
                                  void *out_data,
                                  uint16_t out_size,
                                  uint32_t *out_timestamp_ms)
{
    return efw_mailbox_read_new_owned(mailbox, reader, 0, out_data,
                                      out_size, out_timestamp_ms);
}

#endif /* EFW_ENABLE_ASYNC_IO */
