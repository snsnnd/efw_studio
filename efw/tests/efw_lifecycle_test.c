#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "internal/scheduler.h"
#include "internal/io_internal.h"
#include "efw/io.h"

static int test_failed;

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static efw_status_t task_callback(void *ctx)
{
    (void)ctx;
    return EFW_OK;
}

static void topic_callback(uint16_t topic_id, const void *data, uint16_t size, void *user)
{
    (void)topic_id;
    (void)data;
    (void)size;
    (void)user;
}

int main(void)
{
    static const efw_hal_ops_t hal = {
    .base = { "lifecycle_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    0u,
    0,
    0,
    0,
    0,
    0
};
    static const efw_hal_ops_t second_hal = {
    .base = { "second_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    1u,
    0,
    0,
    0,
    0,
    0
};
    static const efw_scheduler_task_descriptor_t task = {
        .name = "lifecycle_task",
        .fn = task_callback,
        .ctx = 0,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static uint32_t channel_storage[2];
    static uint8_t storage_owner;
    static uint8_t producer_owner;
    static uint8_t consumer_owner;
    static uint32_t channel_value = 7u;
    static uint32_t mailbox_storage;
    static uint8_t mailbox_storage_owner;
    static uint8_t mailbox_publisher_owner;
    static uint8_t mailbox_consumer_owner;
    static uint32_t mailbox_value = 9u;
    uint32_t channel_output = 0u;
    uint32_t mailbox_output = 0u;
    efw_spsc_channel_t channel = { 0 };
    efw_spsc_channel_stats_t channel_stats;
    efw_mailbox_t mailbox = { 0 };
    efw_mailbox_reader_t mailbox_reader;

    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_RESET);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_CONFIGURING) == EFW_OK);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_CONFIGURING);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_ERR_INVALID_STATE);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_FROZEN);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_CONFIGURING) == EFW_ERR_INVALID_STATE);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_ERR_INVALID_STATE);

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_CONFIGURING);
    CHECK(efw_lifecycle_require_configuring() == EFW_OK);
    CHECK(efw_spsc_channel_init_owned(&channel, channel_storage, sizeof(channel_value), 2u,
                                      &storage_owner, &producer_owner,
                                      &consumer_owner) == EFW_OK);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_OK);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &channel_value, sizeof(channel_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_init_owned(&mailbox, &mailbox_storage, sizeof(mailbox_storage),
                                 &mailbox_storage_owner, &mailbox_publisher_owner) == EFW_OK);
    CHECK(efw_mailbox_reader_init_owned(&mailbox_reader, &mailbox_consumer_owner) == EFW_OK);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_OK);
    CHECK(efw_mailbox_publish_owned(&mailbox, &mailbox_publisher_owner,
                                    &mailbox_value, sizeof(mailbox_value), 1u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_hal_register(&hal) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&task) == EFW_OK);
    CHECK(efw_topic_subscribe(1u, topic_callback, 0) == EFW_OK);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_require_configuring() == EFW_ERR_FROZEN);
    CHECK(efw_hal_register(&second_hal) == EFW_ERR_FROZEN);
    CHECK(efw_hal_unregister("lifecycle_hal") == EFW_ERR_FROZEN);
    CHECK(efw_scheduler_register_descriptor_at(&task, 10u) == EFW_ERR_FROZEN);
    CHECK(efw_topic_subscribe(2u, topic_callback, 0) == EFW_ERR_FROZEN);
    CHECK(efw_topic_unsubscribe(1u, topic_callback) == EFW_ERR_FROZEN);
    CHECK(efw_spsc_channel_init(&channel, channel_storage, sizeof(channel_value), 2u) == EFW_ERR_FROZEN);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_count(&channel) == 0u);
    CHECK(efw_spsc_channel_get_stats(&channel, &channel_stats) == EFW_OK);
    CHECK(efw_mailbox_init(&mailbox, &mailbox_storage, sizeof(mailbox_storage)) == EFW_ERR_FROZEN);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_publish_owned(&mailbox, &mailbox_publisher_owner,
                                    &mailbox_value, sizeof(mailbox_value), 2u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_read(&mailbox, &mailbox_output, sizeof(mailbox_output), 0, 0, 0) == EFW_ERR_NOT_FOUND);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &channel_value, sizeof(channel_value)) == EFW_OK);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &channel_output, sizeof(channel_output)) == EFW_OK);
    CHECK(channel_output == channel_value);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_publish_owned(&mailbox, &mailbox_publisher_owner,
                                    &mailbox_value, sizeof(mailbox_value), 3u) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &mailbox_output, sizeof(mailbox_output), 0, 0, 0) == EFW_OK);
    CHECK(mailbox_output == mailbox_value);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_ERR_INVALID_STATE);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &channel_value, sizeof(channel_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &channel_output, sizeof(channel_output)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_OK);
    CHECK(efw_mailbox_publish_owned(&mailbox, &mailbox_publisher_owner,
                                    &mailbox_value, sizeof(mailbox_value), 4u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_OK);
    CHECK(efw_mailbox_reader_init_owned(&mailbox_reader, &mailbox_consumer_owner) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &channel_value, sizeof(channel_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &channel_output, sizeof(channel_output)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_get_stats(&channel, &channel_stats) == EFW_OK);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_publish_owned(&mailbox, &mailbox_publisher_owner,
                                    &mailbox_value, sizeof(mailbox_value), 5u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_mailbox_read(&mailbox, &mailbox_output, sizeof(mailbox_output), 0, 0, 0) == EFW_ERR_NOT_FOUND);
    CHECK(efw_mailbox_reader_init_owned(&mailbox_reader, &mailbox_consumer_owner) == EFW_ERR_INVALID_STATE);
    CHECK(!test_failed);
    return 0;
}
