#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/ds.h"
#include "internal/pool.h"
#include "efw/platform/host.h"

#include <stdatomic.h>
#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static int test_pool_contract(void)
{
    uint8_t storage[12] = { 0u };
    uint8_t bitmap[EFW_POOL_BITMAP_SIZE(3u)] = { 0u };
    uint8_t outside = 0u;
    efw_pool_t pool = { 0 };
    void *blocks[3];
    uint16_t free_count;

    CHECK(efw_pool_init_tracked(&pool, storage, 4u, 3u,
                                bitmap, sizeof(bitmap)) == EFW_OK);
    blocks[0] = efw_pool_alloc(&pool);
    blocks[1] = efw_pool_alloc(&pool);
    blocks[2] = efw_pool_alloc(&pool);
    CHECK(blocks[0] && blocks[1] && blocks[2]);
    CHECK(efw_pool_alloc(&pool) == 0);
    free_count = efw_pool_free_count(&pool);

    /* A rejected reinitialization must not invalidate a usable pool. */
    CHECK(efw_pool_init(&pool, storage, 1u, 3u) == EFW_ERR_INVALID);
    CHECK(efw_pool_is_initialized(&pool));
    CHECK(efw_pool_free_count(&pool) == free_count);
    CHECK(efw_pool_free(&pool, &outside) == EFW_ERR_RANGE);
    CHECK(efw_pool_free(&pool, (uint8_t *)blocks[0] + 1u) == EFW_ERR_RANGE);
    CHECK(efw_pool_free(&pool, blocks[0]) == EFW_OK);
    CHECK(efw_pool_free(&pool, blocks[0]) == EFW_ERR_INVALID_STATE);
    CHECK(efw_pool_alloc(&pool) == blocks[0]);
    CHECK(efw_pool_free(&pool, blocks[0]) == EFW_OK);
    CHECK(efw_pool_free(&pool, blocks[1]) == EFW_OK);
    CHECK(efw_pool_free(&pool, blocks[2]) == EFW_OK);
    CHECK(efw_pool_free_count(&pool) == 3u);

    return 0;
}

static int test_mailbox_contract(void)
{
    uint32_t storage = 0u;
    uint32_t source = 0x11223344u;
    uint32_t output = 0u;
    uint32_t sequence = 0u;
    uint32_t timestamp = 0u;
    uint32_t overwrites = 0u;
    uint8_t storage_owner;
    uint8_t publisher_owner;
    uint8_t consumer_owner;
    uint8_t wrong_owner;
    efw_mailbox_t mailbox = { 0 };
    efw_mailbox_reader_t reader = { 0 };

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_mailbox_init_owned(&mailbox, &storage, sizeof(storage),
                                 &storage_owner, &publisher_owner) == EFW_OK);
    CHECK(efw_mailbox_reader_init_owned(&reader, &consumer_owner) == EFW_OK);
    CHECK(efw_mailbox_init_owned(&mailbox, &storage, 0u,
                                 &storage_owner, &publisher_owner) == EFW_ERR_INVALID);
    CHECK(mailbox.initialized && mailbox.buffer == (uint8_t *)&storage);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);

    CHECK(efw_mailbox_publish_owned(&mailbox, &wrong_owner,
                                    &source, sizeof(source), 10u) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    0, sizeof(source), 10u) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &source, sizeof(uint16_t), 10u) == EFW_ERR_RANGE);
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &source, sizeof(source), 10u) == EFW_OK);
    source = 0x55667788u;
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output),
                           &sequence, &timestamp, &overwrites) == EFW_OK);
    CHECK(output == 0x11223344u && sequence == 1u &&
          timestamp == 10u && overwrites == 0u);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(uint16_t),
                           0, 0, 0) == EFW_ERR_RANGE);
    CHECK(efw_mailbox_read(&mailbox, 0, sizeof(output), 0, 0, 0) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &wrong_owner,
                                     &output, sizeof(output), 0) == EFW_ERR_INVALID);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);

    /* Public counters and sequence are bounded values, not wraparound totals. */
    mailbox.overwrite_count = UINT32_MAX;
    mailbox.sequence = UINT32_MAX;
    reader.last_sequence = UINT32_MAX;
    source = 0xAABBCCDDu;
    CHECK(efw_mailbox_publish_owned(&mailbox, &publisher_owner,
                                    &source, sizeof(source), 20u) == EFW_OK);
    CHECK(mailbox.overwrite_count == UINT32_MAX && mailbox.sequence == 1u);
    CHECK(efw_mailbox_read_new_owned(&mailbox, &reader, &consumer_owner,
                                     &output, sizeof(output), &timestamp) == EFW_OK);
    CHECK(output == source && timestamp == 20u && reader.missed_updates == 0u);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_mailbox_clear(&mailbox) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output), 0, 0, 0) ==
          EFW_ERR_NOT_FOUND);
    CHECK(mailbox.sequence == 1u && mailbox.overwrite_count == UINT32_MAX);

    /* Reinitialize in a new epoch and prove the old state does not block reuse. */
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_mailbox_init(&mailbox, &storage, sizeof(storage)) == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_mailbox_publish(&mailbox, &source, sizeof(source), 30u) == EFW_OK);
    CHECK(efw_mailbox_read(&mailbox, &output, sizeof(output), 0, 0, 0) == EFW_OK);
    CHECK(output == source);

    return 0;
}

static int test_channel_contract(void)
{
    uint32_t storage[3] = { 0u, 0u, 0u };
    uint32_t source = 0x10203040u;
    uint32_t output = 0u;
    uint8_t storage_owner;
    uint8_t producer_owner;
    uint8_t consumer_owner;
    uint8_t wrong_owner;
    efw_spsc_channel_t channel = { 0 };
    efw_spsc_channel_stats_t stats;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_spsc_channel_init_owned(&channel, storage, sizeof(source), 3u,
                                      &storage_owner, &producer_owner,
                                      &consumer_owner) == EFW_OK);
    CHECK(efw_spsc_channel_init_owned(&channel, storage, sizeof(source), 0u,
                                      &storage_owner, &producer_owner,
                                      &consumer_owner) == EFW_ERR_INVALID);
    CHECK(channel.initialized && channel.capacity == 3u);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);

    CHECK(efw_spsc_channel_push_owned(&channel, &wrong_owner,
                                      &source, sizeof(source)) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      0, sizeof(source)) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &source, sizeof(uint16_t)) == EFW_ERR_RANGE);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &source, sizeof(source)) == EFW_OK);
    source = 0x50607080u;
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_OK);
    CHECK(output == 0x10203040u);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     0, sizeof(output)) == EFW_ERR_INVALID);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(uint16_t)) == EFW_ERR_RANGE);

    source = 1u;
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &source, sizeof(source)) == EFW_OK);
    source = 2u;
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &source, sizeof(source)) == EFW_OK);
    source = 3u;
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &source, sizeof(source)) == EFW_OK);
    atomic_store_explicit(&channel.posted_count, UINT32_MAX,
                          memory_order_relaxed);
    atomic_store_explicit(&channel.dropped_count, UINT32_MAX,
                          memory_order_relaxed);
    atomic_store_explicit(&channel.processed_count, UINT32_MAX,
                          memory_order_relaxed);
    atomic_store_explicit(&channel.high_watermark, UINT32_MAX,
                          memory_order_relaxed);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &source, sizeof(source)) == EFW_ERR_FULL);
    CHECK(efw_spsc_channel_pop_owned(&channel, &consumer_owner,
                                     &output, sizeof(output)) == EFW_OK);
    CHECK(efw_spsc_channel_push_owned(&channel, &producer_owner,
                                      &source, sizeof(source)) == EFW_OK);
    CHECK(efw_spsc_channel_get_stats(&channel, &stats) == EFW_OK);
    CHECK(stats.posted_count == UINT32_MAX &&
          stats.dropped_count == UINT32_MAX &&
          stats.processed_count == UINT32_MAX &&
          stats.high_watermark == UINT32_MAX);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_spsc_channel_clear(&channel) == EFW_OK);
    CHECK(efw_spsc_channel_count(&channel) == 0u);
    CHECK(efw_spsc_channel_get_stats(&channel, &stats) == EFW_OK);
    CHECK(stats.posted_count == UINT32_MAX &&
          stats.dropped_count == UINT32_MAX &&
          stats.processed_count == UINT32_MAX &&
          stats.high_watermark == UINT32_MAX);

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_spsc_channel_init(&channel, storage, sizeof(source), 3u) == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_spsc_channel_push(&channel, &source, sizeof(source)) == EFW_OK);
    CHECK(efw_spsc_channel_pop(&channel, &output, sizeof(output)) == EFW_OK);
    CHECK(output == source);

    return 0;
}

int main(void)
{
    CHECK(test_pool_contract() == 0);
    CHECK(test_mailbox_contract() == 0);
    CHECK(test_channel_contract() == 0);
    return 0;
}
