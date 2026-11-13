#ifndef EFW_CHANNEL_H
#define EFW_CHANNEL_H

#include "efw/core/common.h"

#include <stdatomic.h>

/**
 * @brief Fixed-storage lock-free single-producer/single-consumer channel.
 *
 * The producer owns head and the consumer owns tail. The implementation uses
 * C11 acquire/release atomics and caller-provided storage; no critical section
 * or dynamic allocation is used. Capacity is the number of usable elements.
 * The owner fields are borrowed identity tokens; the channel never dereferences
 * or frees them.
 */
typedef struct {
    uint8_t *buffer;
    uint32_t item_size;
    uint32_t capacity;
    _Atomic(uint32_t) head;
    _Atomic(uint32_t) tail;
    /* Physical cursors are owned by producer/consumer respectively.  They
     * are separate from the wrapping absolute counters so non-power-of-two
     * capacities remain FIFO-safe across uint32_t counter wraparound. */
    uint32_t head_index;
    uint32_t tail_index;
    _Atomic(uint32_t) posted_count;
    _Atomic(uint32_t) dropped_count;
    _Atomic(uint32_t) processed_count;
    _Atomic(uint32_t) high_watermark;
    const void *storage_owner;
    const void *producer_owner;
    const void *consumer_owner;
    uint8_t initialized;
} efw_spsc_channel_t;

/** @brief Lock-free channel counters. */
typedef struct {
    uint32_t posted_count;
    uint32_t dropped_count;
    uint32_t processed_count;
    uint32_t high_watermark;
} efw_spsc_channel_stats_t;

/** @brief Initialize a channel over caller-provided storage. */
efw_status_t efw_spsc_channel_init(efw_spsc_channel_t *channel,
                                   void *buffer,
                                   uint32_t item_size,
                                   uint32_t capacity);

/**
 * @brief Initialize a channel and bind borrowed storage/producer/consumer tokens.
 *
 * A non-NULL token must be supplied to the matching *_owned operation. The
 * storage owner is documentation and lifetime metadata; the producer and
 * consumer tokens are checked at runtime.
 */
efw_status_t efw_spsc_channel_init_owned(efw_spsc_channel_t *channel,
                                          void *buffer,
                                          uint32_t item_size,
                                          uint32_t capacity,
                                          const void *storage_owner,
                                          const void *producer_owner,
                                          const void *consumer_owner);

/** @brief Discard queued elements in CONFIGURING or quiescent MAINTENANCE. */
efw_status_t efw_spsc_channel_clear(efw_spsc_channel_t *channel);

/** @brief Push one fixed-size item from a non-ISR producer context. */
efw_status_t efw_spsc_channel_push(efw_spsc_channel_t *channel,
                                   const void *data,
                                   uint32_t data_size);

/** @brief Push using the configured producer identity token. */
efw_status_t efw_spsc_channel_push_owned(efw_spsc_channel_t *channel,
                                         const void *producer_owner,
                                         const void *data,
                                         uint32_t data_size);

/**
 * @brief Push one fixed-size item from an ISR producer.
 *
 * This path requires an initialized platform backend and a lock-free atomic
 * uint32 implementation; it never invokes callbacks or enters a critical
 * section.
 */
efw_status_t efw_spsc_channel_push_isr(efw_spsc_channel_t *channel,
                                       const void *data,
                                       uint32_t data_size);

/** @brief ISR push using the configured producer identity token. */
efw_status_t efw_spsc_channel_push_isr_owned(efw_spsc_channel_t *channel,
                                             const void *producer_owner,
                                             const void *data,
                                             uint32_t data_size);

/** @brief Pop one item from the non-ISR consumer context. */
efw_status_t efw_spsc_channel_pop(efw_spsc_channel_t *channel,
                                  void *out_data,
                                  uint32_t out_size);

/** @brief Pop using the configured consumer identity token. */
efw_status_t efw_spsc_channel_pop_owned(efw_spsc_channel_t *channel,
                                        const void *consumer_owner,
                                        void *out_data,
                                        uint32_t out_size);

/** @brief Return the current approximate item count (zero from ISR context). */
uint32_t efw_spsc_channel_count(const efw_spsc_channel_t *channel);

/** @brief Read channel counters using atomic loads. */
efw_status_t efw_spsc_channel_get_stats(const efw_spsc_channel_t *channel,
                                        efw_spsc_channel_stats_t *out_stats);

#endif
