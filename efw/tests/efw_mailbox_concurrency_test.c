#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "efw/platform/host.h"

#include <stdatomic.h>
#include <threads.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

enum { PUBLISH_COUNT = 5000 };

typedef struct {
    uint32_t value;
    uint32_t inverse;
} mailbox_payload_t;

static efw_mailbox_t mailbox;
static uint8_t mailbox_storage[sizeof(mailbox_payload_t)];
static atomic_bool writer_done;
static atomic_bool corrupted;

static int writer(void *arg)
{
    (void)arg;
    for (uint32_t i = 1u; i <= PUBLISH_COUNT; ++i) {
        mailbox_payload_t payload = { i, ~i };
        if (efw_mailbox_publish(&mailbox, &payload, sizeof(payload), i) != EFW_OK) {
            atomic_store_explicit(&corrupted, true, memory_order_release);
            break;
        }
        thrd_yield();
    }
    atomic_store_explicit(&writer_done, true, memory_order_release);
    return 0;
}

static int reader(void *arg)
{
    (void)arg;
    while (!atomic_load_explicit(&writer_done, memory_order_acquire)) {
        mailbox_payload_t payload;
        efw_status_t status = efw_mailbox_read(&mailbox, &payload, sizeof(payload),
                                               0, 0, 0);
        if (status == EFW_OK && payload.inverse != ~payload.value) {
            atomic_store_explicit(&corrupted, true, memory_order_release);
            return 0;
        }
        thrd_yield();
    }
    return 0;
}

int main(void)
{
    thrd_t writer_thread;
    thrd_t reader_thread;
    int result = -1;
    mailbox_payload_t final_payload;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_mailbox_init(&mailbox, mailbox_storage, sizeof(mailbox_payload_t)) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    atomic_init(&writer_done, false);
    atomic_init(&corrupted, false);
    CHECK(thrd_create(&writer_thread, writer, 0) == thrd_success);
    CHECK(thrd_create(&reader_thread, reader, 0) == thrd_success);
    CHECK(thrd_join(writer_thread, &result) == thrd_success);
    CHECK(result == 0);
    result = -1;
    CHECK(thrd_join(reader_thread, &result) == thrd_success);
    CHECK(result == 0);
    CHECK(!atomic_load_explicit(&corrupted, memory_order_acquire));
    CHECK(efw_mailbox_read(&mailbox, &final_payload, sizeof(final_payload),
                           0, 0, 0) == EFW_OK);
    CHECK(final_payload.value == PUBLISH_COUNT);
    CHECK(final_payload.inverse == ~final_payload.value);
    return 0;
}
