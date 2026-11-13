#include "efw/core/config.h"
#include "efw/core/event.h"
#include "efw/core/lifecycle.h"
#include "efw/platform/platform.h"
#include <string.h>
#include <stdatomic.h>

#if EFW_ENABLE_EVENT

_Static_assert(EFW_EVENT_QUEUE_CAPACITY > 0u,
               "EFW_EVENT_QUEUE_CAPACITY must be greater than zero");
_Static_assert(EFW_EVENT_QUEUE_CAPACITY <= UINT8_MAX,
               "EFW_EVENT_QUEUE_CAPACITY must fit the queue cursors");
_Static_assert(EFW_EVENT_ITEM_MAX_SIZE <= UINT16_MAX,
               "EFW_EVENT_ITEM_MAX_SIZE must fit the public size field");
_Static_assert(EFW_EVENT_NAME_MAX_LEN > 0u,
               "EFW_EVENT_NAME_MAX_LEN must be greater than zero");

typedef struct {
    uint16_t topic_id;
    efw_topic_cb_t cb;
    void *user;
} efw_sub_t;

static efw_sub_t g_subs[EFW_MAX_TOPIC_SUBS];
static size_t g_sub_n;
static _Atomic(uint8_t) g_topic_publishing;

static efw_event_item_t g_event_queue[EFW_EVENT_QUEUE_CAPACITY];
static uint8_t g_eq_head;
static uint8_t g_eq_tail;
static uint8_t g_eq_count;
static volatile uint8_t g_eq_initialized;
static volatile uint8_t g_eq_processing;
static const void *g_eq_consumer_owner;
static uint32_t g_eq_posted_count;
static uint32_t g_eq_dropped_count;
static uint32_t g_eq_processed_count;
static uint32_t g_eq_high_watermark;

static uint32_t event_saturating_increment(uint32_t value)
{
    return value == UINT32_MAX ? UINT32_MAX : value + 1u;
}

static efw_status_t event_require_running(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    return state == EFW_LIFECYCLE_RUNNING ? EFW_OK : EFW_ERR_INVALID_STATE;
}

static efw_status_t event_require_readable(void)
{
    return efw_lifecycle_get_state() == EFW_LIFECYCLE_RESET
        ? EFW_ERR_NOT_READY
        : EFW_OK;
}

static efw_status_t event_require_platform(void)
{
    return efw_platform_is_initialized() ? EFW_OK : EFW_ERR_NOT_READY;
}

static efw_status_t event_require_task_context(void)
{
    return efw_platform_is_initialized() && efw_platform_in_isr()
        ? EFW_ERR_INVALID_STATE
        : EFW_OK;
}

static size_t event_name_length(const char *event_name)
{
    size_t length = 0u;
    if (!event_name) return 0u;
    while (length < EFW_EVENT_NAME_MAX_LEN && event_name[length] != '\0') {
        ++length;
    }
    return length;
}

/*
 * 话题发布是同步路径，队列处理是异步路径：前者适合低延迟通知，后者
 * 通过复制消息把生产者与消费者解耦。队列游标由 platform critical hooks
 * 保护，订阅回调始终在临界区外执行。
 */
efw_status_t efw_topic_clear(void) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (event_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    g_sub_n = 0;
    atomic_store_explicit(&g_topic_publishing, 0u, memory_order_release);
    return EFW_OK;
}

efw_status_t efw_topic_subscribe(uint16_t topic_id, efw_topic_cb_t cb, void *user) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (event_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!cb) return EFW_ERR_INVALID;
    if (g_sub_n >= EFW_MAX_TOPIC_SUBS) return EFW_ERR_FULL;
    g_subs[g_sub_n++] = (efw_sub_t){ topic_id, cb, user };
    return EFW_OK;
}

efw_status_t efw_topic_unsubscribe(uint16_t topic_id, efw_topic_cb_t cb) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (event_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    if (!cb) return EFW_ERR_INVALID;
    for (size_t i = 0; i < g_sub_n; ++i) {
        if (g_subs[i].topic_id == topic_id && g_subs[i].cb == cb) {
            g_subs[i] = g_subs[--g_sub_n];
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_topic_publish(uint16_t topic_id, const void *data, uint16_t size) {
    uint8_t expected = 0u;
    efw_status_t lifecycle_status = event_require_running();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (size > 0u && !data) return EFW_ERR_INVALID;
    if (efw_platform_is_initialized() && efw_platform_in_isr()) {
        return EFW_ERR_INVALID_STATE;
    }
    if (!atomic_compare_exchange_strong_explicit(&g_topic_publishing, &expected, 1u,
                                                  memory_order_acq_rel,
                                                  memory_order_acquire)) {
        return EFW_ERR_NOT_READY;
    }
    for (size_t i = 0; i < g_sub_n; ++i) {
        if (g_subs[i].topic_id == topic_id) {
            g_subs[i].cb(topic_id, data, size, g_subs[i].user);
        }
    }
    atomic_store_explicit(&g_topic_publishing, 0u, memory_order_release);
    return EFW_OK;
}

efw_status_t efw_event_queue_init_owned(const void *consumer_owner) {
    efw_status_t lifecycle_status = efw_lifecycle_require_configuring();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (event_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    efw_platform_critical_state_t critical_state = efw_platform_critical_enter();
    if (g_eq_processing) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_NOT_READY;
    }
    g_eq_head = 0;
    g_eq_tail = 0;
    g_eq_count = 0;
    g_eq_initialized = 0u;
    g_eq_processing = 0u;
    g_eq_consumer_owner = consumer_owner;
    g_eq_posted_count = 0u;
    g_eq_dropped_count = 0u;
    g_eq_processed_count = 0u;
    g_eq_high_watermark = 0u;
    efw_platform_memory_barrier();
    g_eq_initialized = 1u;
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_event_queue_init(void)
{
    return efw_event_queue_init_owned(0);
}

static efw_status_t queue_post(uint16_t topic_id, const char *event_name,
                               size_t event_name_len, const void *data, uint16_t size) {
    efw_platform_critical_state_t critical_state;
    efw_status_t lifecycle_status = event_require_running();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (event_require_platform() != EFW_OK) return EFW_ERR_NOT_READY;
    /* 先检查容量和边界，再写 tail，确保失败不会改变队列状态。 */
    if (size > 0 && !data) return EFW_ERR_INVALID;
    if (size > EFW_EVENT_ITEM_MAX_SIZE) return EFW_ERR_RANGE;
    if (event_name_len >= EFW_EVENT_NAME_MAX_LEN) return EFW_ERR_RANGE;

    critical_state = efw_platform_critical_enter();
    if (!g_eq_initialized) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_NOT_READY;
    }
    if (g_eq_count >= EFW_EVENT_QUEUE_CAPACITY) {
        g_eq_dropped_count = event_saturating_increment(g_eq_dropped_count);
        efw_platform_memory_barrier();
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_FULL;
    }
    efw_event_item_t *item = &g_event_queue[g_eq_tail];
    item->topic_id = topic_id;
    if (event_name) {
        memcpy(item->event_name, event_name, event_name_len + 1u);
    } else {
        item->event_name[0] = '\0';
    }
    item->size = size;
    if (data && size > 0) {
        memcpy(item->data, data, size);
    }
    efw_platform_memory_barrier();
    g_eq_tail = (uint8_t)((g_eq_tail + 1u) % EFW_EVENT_QUEUE_CAPACITY);
    g_eq_count++;
    g_eq_posted_count = event_saturating_increment(g_eq_posted_count);
    if (g_eq_count > g_eq_high_watermark) g_eq_high_watermark = g_eq_count;
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_event_queue_post(uint16_t topic_id, const void *data, uint16_t size) {
    if (efw_platform_is_initialized() && efw_platform_in_isr()) {
        return EFW_ERR_INVALID_STATE;
    }
    return queue_post(topic_id, 0, 0u, data, size);
}

efw_status_t efw_event_queue_post_isr(uint16_t topic_id, const void *data, uint16_t size) {
    if (!efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    if (!efw_platform_in_isr()) return EFW_ERR_INVALID_STATE;
    return queue_post(topic_id, 0, 0u, data, size);
}

efw_status_t efw_event_queue_post_named(uint16_t topic_id, const char *event_name, const void *data, uint16_t size) {
    efw_status_t lifecycle_status = event_require_running();
    size_t event_name_len;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (efw_platform_is_initialized() && efw_platform_in_isr()) {
        return EFW_ERR_INVALID_STATE;
    }
    if (!event_name || event_name[0] == '\0') return EFW_ERR_INVALID;
    event_name_len = event_name_length(event_name);
    return queue_post(topic_id, event_name, event_name_len, data, size);
}

static uint8_t queue_count_snapshot(void) {
    efw_platform_critical_state_t critical_state = efw_platform_critical_enter();
    uint8_t count = g_eq_count;
    efw_platform_critical_exit(critical_state);
    return count;
}

static bool queue_pop(efw_event_item_t *out_item) {
    efw_platform_critical_state_t critical_state;
    if (!out_item) return false;

    critical_state = efw_platform_critical_enter();
    if (g_eq_count == 0u) {
        efw_platform_critical_exit(critical_state);
        return false;
    }
    *out_item = g_event_queue[g_eq_head];
    g_eq_head = (uint8_t)((g_eq_head + 1u) % EFW_EVENT_QUEUE_CAPACITY);
    g_eq_count--;
    g_eq_processed_count = event_saturating_increment(g_eq_processed_count);
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    return true;
}

static bool queue_begin_processing(const void *consumer_owner, efw_status_t *out_status)
{
    efw_platform_critical_state_t critical_state = efw_platform_critical_enter();
    if (!g_eq_initialized) {
        efw_platform_critical_exit(critical_state);
        if (out_status) *out_status = EFW_ERR_NOT_READY;
        return false;
    }
    if (g_eq_consumer_owner != consumer_owner) {
        efw_platform_critical_exit(critical_state);
        if (out_status) *out_status = EFW_ERR_INVALID;
        return false;
    }
    if (g_eq_processing) {
        efw_platform_critical_exit(critical_state);
        if (out_status) *out_status = EFW_ERR_NOT_READY;
        return false;
    }
    g_eq_processing = 1u;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    if (out_status) *out_status = EFW_OK;
    return true;
}

static void queue_end_processing(void)
{
    efw_platform_critical_state_t critical_state = efw_platform_critical_enter();
    g_eq_processing = 0u;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
}

static efw_status_t queue_process(const void *consumer_owner) {
    efw_status_t lifecycle_status = event_require_running();
    efw_status_t begin_status;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (event_require_platform() != EFW_OK) return EFW_ERR_NOT_READY;
    if (efw_platform_in_isr()) {
        return EFW_ERR_INVALID_STATE;
    }
    /* 只处理进入本函数时已经存在的消息；回调中新发布的消息留到下轮。 */
    if (!queue_begin_processing(consumer_owner, &begin_status)) return begin_status;
    uint8_t to_process = queue_count_snapshot();
    while (to_process > 0u) {
        efw_event_item_t item;
        if (!queue_pop(&item)) break;
        to_process--;
        efw_status_t s = efw_topic_publish(item.topic_id,
                                           item.size > 0 ? item.data : 0,
                                           item.size);
        if (s != EFW_OK) {
            queue_end_processing();
            return s;
        }
    }
    queue_end_processing();
    return EFW_OK;
}

efw_status_t efw_event_queue_process(void)
{
    return queue_process(0);
}

efw_status_t efw_event_queue_process_owned(const void *consumer_owner)
{
    return queue_process(consumer_owner);
}

static efw_status_t queue_process_ex(const void *consumer_owner,
                                     efw_event_dispatch_fn dispatch)
{
    efw_status_t lifecycle_status = event_require_running();
    efw_status_t begin_status;
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!dispatch) return EFW_ERR_INVALID;
    if (event_require_platform() != EFW_OK) return EFW_ERR_NOT_READY;
    if (efw_platform_in_isr()) {
        return EFW_ERR_INVALID_STATE;
    }
    if (!queue_begin_processing(consumer_owner, &begin_status)) return begin_status;
    uint8_t to_process = queue_count_snapshot();
    while (to_process > 0u) {
        efw_event_item_t item;
        if (!queue_pop(&item)) break;
        to_process--;
        dispatch(item.event_name[0] ? item.event_name : 0, item.topic_id,
                 item.size > 0 ? item.data : 0, item.size);
    }
    queue_end_processing();
    return EFW_OK;
}

efw_status_t efw_event_queue_process_ex(efw_event_dispatch_fn dispatch)
{
    return queue_process_ex(0, dispatch);
}

efw_status_t efw_event_queue_process_ex_owned(const void *consumer_owner,
                                              efw_event_dispatch_fn dispatch)
{
    return queue_process_ex(consumer_owner, dispatch);
}

uint8_t efw_event_queue_count(void) {
    if (event_require_task_context() != EFW_OK) return 0u;
    efw_platform_critical_state_t critical_state = efw_platform_critical_enter();
    uint8_t count = efw_platform_is_initialized() && g_eq_initialized ? g_eq_count : 0u;
    efw_platform_critical_exit(critical_state);
    return count;
}

efw_status_t efw_event_queue_get_stats(efw_event_queue_stats_t *out_stats)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t lifecycle_status = event_require_readable();
    if (lifecycle_status != EFW_OK) return lifecycle_status;
    if (!out_stats) return EFW_ERR_INVALID;
    if (event_require_platform() != EFW_OK) return EFW_ERR_NOT_READY;
    if (event_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    critical_state = efw_platform_critical_enter();
    if (!g_eq_initialized) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_NOT_READY;
    }
    out_stats->posted_count = g_eq_posted_count;
    out_stats->dropped_count = g_eq_dropped_count;
    out_stats->processed_count = g_eq_processed_count;
    out_stats->high_watermark = g_eq_high_watermark;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

#endif
