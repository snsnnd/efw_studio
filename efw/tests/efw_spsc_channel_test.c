#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "efw/platform/host.h"

#include <stdint.h>
#include <stdatomic.h>
#include <threads.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

enum {
    CONCURRENT_MESSAGE_COUNT = 4000,
    CONCURRENT_CHANNEL_CAPACITY = 32
};

typedef struct {
    uint32_t value;
    uint32_t inverse;
} concurrent_payload_t;

static efw_spsc_channel_t concurrent_channel;
static concurrent_payload_t concurrent_storage[CONCURRENT_CHANNEL_CAPACITY];
static uint8_t concurrent_storage_owner;
static uint8_t concurrent_producer_owner;
static uint8_t concurrent_consumer_owner;
static atomic_bool concurrent_failed;
static atomic_bool concurrent_producer_done;

static void concurrent_fail(void)
{
    atomic_store_explicit(&concurrent_failed, true, memory_order_release);
}

static int concurrent_producer(void *arg)
{
    (void)arg;
    for (uint32_t value = 1u; value <= CONCURRENT_MESSAGE_COUNT; ++value) {
        concurrent_payload_t payload = { value, ~value };
        efw_status_t status;
        do {
            if (atomic_load_explicit(&concurrent_failed, memory_order_acquire)) {
                atomic_store_explicit(&concurrent_producer_done, true,
                                      memory_order_release);
                return 0;
            }
            status = efw_spsc_channel_push_owned(
                &concurrent_channel, &concurrent_producer_owner,
                &payload, sizeof(payload));
            if (status == EFW_ERR_FULL) thrd_yield();
        } while (status == EFW_ERR_FULL);
        if (status != EFW_OK) {
            concurrent_fail();
            atomic_store_explicit(&concurrent_producer_done, true,
                                  memory_order_release);
            return 0;
        }
    }
    atomic_store_explicit(&concurrent_producer_done, true, memory_order_release);
    return 0;
}

static int concurrent_consumer(void *arg)
{
    uint32_t expected = 1u;
    (void)arg;
    while (expected <= CONCURRENT_MESSAGE_COUNT &&
           !atomic_load_explicit(&concurrent_failed, memory_order_acquire)) {
        concurrent_payload_t payload;
        efw_status_t status = efw_spsc_channel_pop_owned(
            &concurrent_channel, &concurrent_consumer_owner,
            &payload, sizeof(payload));
        if (status == EFW_ERR_NOT_FOUND) {
            thrd_yield();
            continue;
        }
        if (status != EFW_OK || payload.value != expected ||
            payload.inverse != ~payload.value) {
            concurrent_fail();
            return 0;
        }
        ++expected;
    }
    return 0;
}

int main(void)
{
    uint32_t storage[3] = { 0u, 0u, 0u };
    uint32_t wrap_storage[3] = { 0u, 0u, 0u };
    uint8_t storage_owner;
    uint8_t producer_owner;
    uint8_t consumer_owner;
    uint8_t wrong_owner;
    uint32_t value1 = 1u;
    uint32_t value2 = 2u;
    uint32_t value3 = 3u;
    uint32_t value4 = 4u;
    uint32_t wrap_value;
    uint32_t output = 0u;
    efw_spsc_channel_t channel = { 0 };
    efw_spsc_channel_t wrap_channel = { 0 };
    efw_spsc_channel_stats_t stats;
    thrd_t producer_thread;
    thrd_t consumer_thread;
    int producer_result = -1;
    int consumer_result = -1;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_spsc_channel_init(0, storage, sizeof(value1), 3u) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_init(&channel, 0, sizeof(value1), 3u) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_init(&channel, storage, 0u, 3u) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_init(&channel, storage, sizeof(value1), 0u) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_init(&channel, storage, sizeof(value1),
                                UINT32_MAX / 2u + 1u) == EFW_ERR_RANGE);
    CHECK(efw_spsc_channel_init_owned(&channel, storage, sizeof(value1), 3u,
                                      &storage_owner, &producer_owner,
                                      &consumer_owner) == EFW_OK);
    CHECK(efw_spsc_channel_init(&wrap_channel, wrap_storage, sizeof(value1), 3u) == EFW_OK);
    CHECK(efw_spsc_channel_init_owned(
        &concurrent_channel, concurrent_storage, sizeof(concurrent_payload_t),
        CONCURRENT_CHANNEL_CAPACITY, &concurrent_storage_owner,
        &concurrent_producer_owner, &concurrent_consumer_owner) == EFW_OK);
    CHECK(channel.storage_owner == &storage_owner);
    CHECK(channel.producer_owner == &producer_owner);
    CHECK(channel.consumer_owner == &consumer_owner);
    CHECK(efw_spsc_channel_count(&channel) == 0u);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &value1, sizeof(uint16_t)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_OK);
    CHECK(efw_spsc_channel_get_stats(0, &stats) == EFW_ERR_INVALID);

    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_init_owned(&channel, storage, sizeof(value1), 3u,
                                      &storage_owner, &producer_owner,
                                      &consumer_owner) == EFW_ERR_FROZEN);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    atomic_store_explicit(&wrap_channel.head, UINT32_MAX, memory_order_relaxed);
    atomic_store_explicit(&wrap_channel.tail, UINT32_MAX, memory_order_relaxed);
    CHECK(efw_spsc_channel_push(&wrap_channel, &value1, sizeof(value1)) == EFW_OK);
    CHECK(efw_spsc_channel_push(&wrap_channel, &value2, sizeof(value2)) == EFW_OK);
    CHECK(efw_spsc_channel_pop(&wrap_channel, &output, sizeof(output)) == EFW_OK);
    CHECK(output == value1);
    CHECK(efw_spsc_channel_pop(&wrap_channel, &output, sizeof(output)) == EFW_OK);
    CHECK(output == value2);
    atomic_store_explicit(&wrap_channel.head, UINT32_MAX - 5000u,
                          memory_order_relaxed);
    atomic_store_explicit(&wrap_channel.tail, UINT32_MAX - 5000u,
                          memory_order_relaxed);
    wrap_channel.head_index = 0u;
    wrap_channel.tail_index = 0u;
    for (uint32_t i = 0u; i < 10000u; ++i) {
        wrap_value = i;
        CHECK(efw_spsc_channel_push(&wrap_channel, &wrap_value,
                                    sizeof(wrap_value)) == EFW_OK);
        CHECK(efw_spsc_channel_pop(&wrap_channel, &output,
                                   sizeof(output)) == EFW_OK);
        CHECK(output == wrap_value);
    }
    atomic_init(&concurrent_failed, false);
    atomic_init(&concurrent_producer_done, false);
    CHECK(thrd_create(&producer_thread, concurrent_producer, 0) == thrd_success);
    CHECK(thrd_create(&consumer_thread, concurrent_consumer, 0) == thrd_success);
    CHECK(thrd_join(producer_thread, &producer_result) == thrd_success);
    CHECK(thrd_join(consumer_thread, &consumer_result) == thrd_success);
    CHECK(producer_result == 0 && consumer_result == 0);
    CHECK(!atomic_load_explicit(&concurrent_failed, memory_order_acquire));
    CHECK(atomic_load_explicit(&concurrent_producer_done, memory_order_acquire));
    CHECK(efw_spsc_channel_get_stats(&concurrent_channel, &stats) == EFW_OK);
    CHECK(stats.posted_count == CONCURRENT_MESSAGE_COUNT);
    CHECK(stats.processed_count == CONCURRENT_MESSAGE_COUNT);
    CHECK(stats.high_watermark > 0u &&
          stats.high_watermark <= CONCURRENT_CHANNEL_CAPACITY);
    efw_platform_host_set_isr(true);
    CHECK(efw_spsc_channel_push_isr_owned(&channel, &producer_owner,
                                          &value1, sizeof(value1)) == EFW_OK);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_count(&channel) == 0u);
    CHECK(efw_spsc_channel_get_stats(&channel, &stats) == EFW_ERR_INVALID_STATE);
    efw_platform_host_set_isr(false);
    CHECK(efw_spsc_channel_push_owned(&channel, &wrong_owner,
                                      &value1, sizeof(value1)) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &value2, sizeof(value2)) == EFW_OK);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &value3, sizeof(value3)) == EFW_OK);
    CHECK(efw_spsc_channel_count(&channel) == 3u);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &value4, sizeof(value4)) == EFW_ERR_FULL);
    CHECK(efw_spsc_channel_push(&channel, &value4, sizeof(value4)) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_pop(&channel, &output, sizeof(output)) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_pop_owned(&channel, &wrong_owner,
                                    &output, sizeof(output)) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_get_stats(&channel, &stats) == EFW_OK);
    CHECK(stats.posted_count == 3u && stats.dropped_count == 1u);
    CHECK(stats.processed_count == 0u && stats.high_watermark == 3u);

    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_OK);
    CHECK(output == value1);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_OK);
    CHECK(output == value2);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &value4, sizeof(value4)) == EFW_OK);
    CHECK(efw_spsc_channel_count(&channel) == 2u);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_OK);
    CHECK(output == value3);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_OK);
    CHECK(output == value4);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_ERR_NOT_FOUND);
    CHECK(efw_spsc_channel_count(&channel) == 0u);
    CHECK(efw_spsc_channel_get_stats(&channel, &stats) == EFW_OK);
    CHECK(stats.posted_count == 4u && stats.dropped_count == 1u);
    CHECK(stats.processed_count == 4u && stats.high_watermark == 3u);
    CHECK(efw_platform_host_critical_depth() == 0u);
    CHECK(efw_spsc_channel_push_isr_owned(&channel, &producer_owner,
                                          &value1, sizeof(value1)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_OK);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &value1, sizeof(value1)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_get_stats(&channel, &stats) == EFW_OK);
    CHECK(stats.posted_count == 4u && stats.dropped_count == 1u);
    CHECK(stats.processed_count == 4u && stats.high_watermark == 3u);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_ERR_INVALID_STATE);
    CHECK(efw_spsc_channel_get_stats(&channel, &stats) == EFW_OK);
    return 0;
}
