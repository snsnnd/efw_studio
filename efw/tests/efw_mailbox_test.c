#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "efw/platform/host.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

int main(void)
{
    uint32_t storage = 0u;
    uint32_t first_value = 42u;
    uint32_t second_value = 84u;
    uint32_t third_value = 168u;
    uint32_t output = 0u;
    uint32_t sequence = 0u;
    uint32_t timestamp = 0u;
    uint32_t overwrites = 0u;
    uint32_t sequence_before_clear = 0u;
    uint32_t overwrites_before_clear = 0u;
    uint8_t storage_owner;
    uint8_t publisher_owner;
    uint8_t consumer_owner;
    uint8_t second_consumer_owner;
    uint8_t wrong_owner;
    efw_mailbox_t mailbox = { 0 };
    efw_mailbox_reader_t reader = { 0 };
    efw_mailbox_reader_t second_reader = { 0 };

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_mailbox_init(0, &storage, sizeof(storage)) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_init(&mailbox, 0, sizeof(storage)) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_init(&mailbox, &storage, 0u) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_init_owned(&mailbox, &storage, sizeof(storage),
                                 &storage_owner, &publisher_owner) == EFW_OK);
    CHECK(mailbox.storage_owner == &storage_owner);
    CHECK(mailbox.publisher_owner == &publisher_owner);
    CHECK(efw_mailbox_reader_init(0) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_reader_init_owned(&reader, &consumer_owner) == EFW_OK);
    CHECK(efw_mailbox_reader_init_owned(&second_reader, &second_consumer_owner) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output),
                           &sequence, &timestamp, &overwrites) == EFW_ERR_NOT_FOUND);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &first_value, sizeof(uint16_t), 10u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_mailbox_init(&mailbox, &storage, sizeof(storage)) == EFW_ERR_FROZEN);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_publish_owned(&mailbox, &wrong_owner,
                                    &first_value, sizeof(first_value), 10u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_mailbox_publish(&mailbox, &first_value, sizeof(first_value), 10u) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_publish_owned(&mailbox, &wrong_owner,
                                    &first_value, sizeof(first_value), 10u) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &first_value, sizeof(uint16_t), 10u) == EFW_ERR_RANGE);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &first_value, sizeof(first_value), 100u) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output),
                           &sequence, &timestamp, &overwrites) == EFW_OK);
    CHECK(output == first_value);
    CHECK(sequence == 1u && timestamp == 100u && overwrites == 0u);
    CHECK(efw_mailbox_read_new(&mailbox, &reader, &output, sizeof(output), &timestamp) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &wrong_owner,
                                     &output, sizeof(output), &timestamp) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == first_value && timestamp == 100u && reader.missed_updates == 0u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &second_reader, &second_consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == first_value && timestamp == 100u &&
          second_reader.missed_updates == 0u);

    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &second_value, sizeof(second_value), 110u) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output),
                           &sequence, &timestamp, &overwrites) == EFW_OK);
    CHECK(output == second_value);
    CHECK(sequence == 2u && timestamp == 110u && overwrites == 1u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == second_value && timestamp == 110u && reader.missed_updates == 0u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), 0) == EFW_ERR_NOT_READY);

    CHECK(efw_mailbox_publish_isr_owned(&mailbox, &publisher_owner,
                                        &third_value, sizeof(third_value), 115u) == EFW_ERR_INVALID_STATE);
    efw_platform_host_set_isr(true);
    CHECK(efw_mailbox_publish_isr(&mailbox, &third_value, sizeof(third_value), 120u) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_publish_isr_owned(&mailbox, &publisher_owner,
                                         &third_value, sizeof(third_value), 120u) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output),
                           &sequence, &timestamp, &overwrites) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_ERR_INVALID_STATE);
    efw_platform_host_set_isr(false);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output),
                           &sequence, &timestamp, &overwrites) == EFW_OK);
    CHECK(output == third_value);
    CHECK(sequence == 3u && timestamp == 120u && overwrites == 2u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == third_value && timestamp == 120u && reader.missed_updates == 0u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &second_reader, &second_consumer_owner,
                                      &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == third_value && timestamp == 120u &&
          second_reader.missed_updates == 1u);
    CHECK(efw_platform_host_critical_depth() == 0u);
    CHECK(efw_platform_host_barrier_count() > 0u);

    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(uint16_t), 0, 0, 0) == EFW_ERR_RANGE);
    CHECK(efw_mailbox_read(&mailbox, 0, sizeof(output), 0, 0, 0) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &first_value, sizeof(first_value), 130u) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output),
                           &sequence, &timestamp, &overwrites) == EFW_OK);
    CHECK(output == first_value);
    CHECK(sequence == 4u && timestamp == 130u && overwrites == 3u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == first_value && timestamp == 130u && reader.missed_updates == 0u);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &second_value, sizeof(second_value), 140u) == EFW_OK);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &third_value, sizeof(third_value), 150u) == EFW_OK);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == third_value && timestamp == 150u && reader.missed_updates == 1u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), 0) == EFW_ERR_NOT_READY);
    mailbox.sequence = UINT32_MAX;
    mailbox.has_value = 1u;
    reader.last_sequence = UINT32_MAX;
    reader.missed_updates = 0u;
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &first_value, sizeof(first_value), 155u) == EFW_OK);
    CHECK(mailbox.sequence == 1u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == first_value && timestamp == 155u && reader.missed_updates == 0u);
    sequence_before_clear = mailbox.sequence;
    overwrites_before_clear = mailbox.overwrite_count;
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &first_value, sizeof(first_value), 160u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_OK);
    CHECK(mailbox.sequence == sequence_before_clear);
    CHECK(mailbox.overwrite_count == overwrites_before_clear);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output), 0, 0, 0) == EFW_ERR_NOT_FOUND);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &first_value, sizeof(first_value), 170u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output), 0, 0, 0) == EFW_ERR_NOT_FOUND);
    return 0;
}
