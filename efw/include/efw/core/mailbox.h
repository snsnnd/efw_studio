#ifndef EFW_MAILBOX_H
#define EFW_MAILBOX_H

#include "efw/core/common.h"

/**
 * @brief Fixed-storage latest-value mailbox.
 *
 * The caller owns buffer storage. Publishing replaces the previous value;
 * reading observes the current value without consuming it. Sequence numbers
 * start at one and zero means that no value has been published yet.
 */
typedef struct {
    uint8_t *buffer;
    uint16_t item_size;
    volatile uint32_t sequence;
    volatile uint32_t timestamp_ms;
    volatile uint32_t overwrite_count;
    volatile uint8_t has_value;
    const void *storage_owner;
    const void *publisher_owner;
    uint8_t initialized;
} efw_mailbox_t;

/** @brief Per-consumer cursor for detecting replaced latest values. */
typedef struct {
    uint32_t last_sequence;
    uint32_t missed_updates;
    const void *consumer_owner;
    uint8_t initialized;
} efw_mailbox_reader_t;

/** @brief Bind a mailbox to caller-provided fixed storage. */
efw_status_t efw_mailbox_init(efw_mailbox_t *mailbox, void *buffer, uint16_t item_size);

/**
 * @brief Bind fixed storage and borrowed owner tokens during CONFIGURING.
 *
 * The mailbox never dereferences or frees owner tokens. A configured publisher
 * token is checked by publish operations; storage ownership documents the
 * buffer lifetime and is exposed for diagnostics.
 */
efw_status_t efw_mailbox_init_owned(efw_mailbox_t *mailbox,
                                    void *buffer,
                                    uint16_t item_size,
                                    const void *storage_owner,
                                    const void *publisher_owner);

/** @brief Clear the current value while preserving sequence and overwrite statistics. */
efw_status_t efw_mailbox_clear(efw_mailbox_t *mailbox);

/** @brief Publish a fixed-size value from task/non-ISR context. */
efw_status_t efw_mailbox_publish(efw_mailbox_t *mailbox,
                                  const void *data,
                                  uint16_t data_size,
                                  uint32_t timestamp_ms);

/** @brief Publish using the configured publisher identity token. */
efw_status_t efw_mailbox_publish_owned(efw_mailbox_t *mailbox,
                                       const void *publisher_owner,
                                       const void *data,
                                       uint16_t data_size,
                                       uint32_t timestamp_ms);

/**
 * @brief Publish a fixed-size value from an ISR.
 *
 * The platform backend must be initialized before using this path. It copies
 * the bounded value and never invokes a callback.
 */
efw_status_t efw_mailbox_publish_isr(efw_mailbox_t *mailbox,
                                     const void *data,
                                     uint16_t data_size,
                                     uint32_t timestamp_ms);

/** @brief ISR publish using the configured publisher identity token. */
efw_status_t efw_mailbox_publish_isr_owned(efw_mailbox_t *mailbox,
                                           const void *publisher_owner,
                                           const void *data,
                                           uint16_t data_size,
                                           uint32_t timestamp_ms);

/**
 * @brief Read the current value without consuming it from task context.
 *
 * Output metadata pointers are optional. The returned sequence can be retained
 * by the consumer to detect that one or more newer values replaced its prior
 * observation. This is an unbound snapshot operation; use read_new_owned() for
 * a cursor with an enforced consumer identity token.
 */
efw_status_t efw_mailbox_read(const efw_mailbox_t *mailbox,
                              void *out_data,
                              uint16_t out_size,
                              uint32_t *out_sequence,
                              uint32_t *out_timestamp_ms,
                              uint32_t *out_overwrite_count);

/** @brief Reset a consumer cursor from task context; the next value is new. */
efw_status_t efw_mailbox_reader_init(efw_mailbox_reader_t *reader);

/** @brief Reset a reader and bind its borrowed consumer identity token. */
efw_status_t efw_mailbox_reader_init_owned(efw_mailbox_reader_t *reader,
                                           const void *consumer_owner);

/**
 * @brief Read only when the mailbox has a newer sequence for this consumer.
 *
 * Returns EFW_ERR_NOT_FOUND before the first publish and EFW_ERR_NOT_READY when
 * the consumer has already observed the current sequence. missed_updates is
 * cumulative and saturates at UINT32_MAX.
 */
efw_status_t efw_mailbox_read_new(const efw_mailbox_t *mailbox,
                                  efw_mailbox_reader_t *reader,
                                  void *out_data,
                                  uint16_t out_size,
                                  uint32_t *out_timestamp_ms);

/** @brief Read a newer value using the configured reader identity token. */
efw_status_t efw_mailbox_read_new_owned(const efw_mailbox_t *mailbox,
                                        efw_mailbox_reader_t *reader,
                                        const void *consumer_owner,
                                        void *out_data,
                                        uint16_t out_size,
                                        uint32_t *out_timestamp_ms);

#endif
