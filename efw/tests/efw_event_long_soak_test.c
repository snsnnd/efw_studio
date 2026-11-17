#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "efw/platform/host.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

enum {
    EVENT_BATCH_COUNT = 2000u,
    EVENT_DROP_ATTEMPTS = 10000u
};

static uint32_t callback_count;
static uint8_t callback_failed;

static void verify_event(uint16_t topic_id, const void *data, uint16_t size, void *user)
{
    uint32_t value;

    (void)user;
    if (topic_id != 7u || !data || size != sizeof(value)) {
        callback_failed = 1u;
        return;
    }
    value = *(const uint32_t *)data;
    if (value != callback_count) callback_failed = 1u;
    ++callback_count;
}

int main(void)
{
    static uint8_t consumer_owner;
    uint32_t value;
    uint32_t expected_messages;
    efw_event_queue_stats_t stats;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_topic_subscribe(7u, verify_event, 0) == EFW_OK);
    CHECK(efw_event_queue_init_owned(&consumer_owner) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);

    efw_platform_host_set_isr(true);
    value = 0u;
    CHECK(efw_event_queue_post(7u, &value, sizeof(value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_count() == 0u);
    CHECK(efw_event_queue_get_stats(&stats) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_process_owned(&consumer_owner) == EFW_ERR_INVALID_STATE);
    efw_platform_host_set_isr(false);

    for (uint8_t i = 0u; i < EFW_EVENT_QUEUE_CAPACITY; ++i) {
        value = (uint32_t)i;
        CHECK(efw_event_queue_post(7u, &value, sizeof(value)) == EFW_OK);
    }
    for (uint32_t i = 0u; i < EVENT_DROP_ATTEMPTS; ++i) {
        value = 0x80000000u + i;
        CHECK(efw_event_queue_post(7u, &value, sizeof(value)) == EFW_ERR_FULL);
    }
    CHECK(efw_event_queue_count() == EFW_EVENT_QUEUE_CAPACITY);
    CHECK(efw_event_queue_process_owned(&consumer_owner) == EFW_OK);
    CHECK(callback_count == EFW_EVENT_QUEUE_CAPACITY);

    for (uint32_t batch = 0u; batch < EVENT_BATCH_COUNT; ++batch) {
        for (uint8_t i = 0u; i < EFW_EVENT_QUEUE_CAPACITY; ++i) {
            value = callback_count + (uint32_t)i;
            CHECK(efw_event_queue_post(7u, &value, sizeof(value)) == EFW_OK);
        }
        CHECK(efw_event_queue_count() == EFW_EVENT_QUEUE_CAPACITY);
        CHECK(efw_event_queue_process_owned(&consumer_owner) == EFW_OK);
        CHECK(efw_event_queue_count() == 0u);
    }

    expected_messages = (uint32_t)EFW_EVENT_QUEUE_CAPACITY *
                        (EVENT_BATCH_COUNT + 1u);
    CHECK(callback_count == expected_messages);
    CHECK(callback_failed == 0u);
    CHECK(efw_event_queue_get_stats(&stats) == EFW_OK);
    CHECK(stats.posted_count == expected_messages);
    CHECK(stats.processed_count == expected_messages);
    CHECK(stats.dropped_count == EVENT_DROP_ATTEMPTS);
    CHECK(stats.high_watermark == EFW_EVENT_QUEUE_CAPACITY);
    CHECK(efw_event_queue_count() == 0u);

    return 0;
}
