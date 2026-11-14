#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/scheduler.h"
#include "efw/platform/host.h"

#include <threads.h>
#include <stdint.h>
#include <stdatomic.h>
#include <string.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

enum {
    WORKER_COUNT = 4,
    ITERATIONS = 5000,
    SCHEDULER_STRESS_ITERATIONS = 4000,
    SCHEDULER_STRESS_UNREGISTER_ATTEMPTS = 100000,
    EVENT_STRESS_PRODUCER_COUNT = 2,
    EVENT_STRESS_MESSAGE_COUNT = 1000,
    EVENT_STRESS_TOPIC_ID = 77
};

static uint32_t protected_counter;
static atomic_bool scheduler_callback_entered;
static atomic_bool scheduler_callback_release;
static uint32_t scheduler_callback_runs;
static uint32_t module_stop_calls;
static atomic_bool scheduler_stress_failed;
static atomic_uint scheduler_stress_callback_runs;
static atomic_bool event_stress_failed;
static atomic_uint event_stress_producers_done;
static atomic_uint event_stress_consumed;
static uint8_t event_stress_seen[EVENT_STRESS_PRODUCER_COUNT]
                                 [EVENT_STRESS_MESSAGE_COUNT];
static uint8_t event_stress_consumer_owner;
static uint8_t event_stress_wrong_consumer_owner;

static efw_status_t blocking_scheduler_task(void *ctx)
{
    (void)ctx;
    ++scheduler_callback_runs;
    atomic_store_explicit(&scheduler_callback_entered, true, memory_order_release);
    while (!atomic_load_explicit(&scheduler_callback_release, memory_order_acquire)) {
        thrd_yield();
    }
    return EFW_OK;
}

static efw_status_t blocking_module_poll(void *ctx)
{
    return blocking_scheduler_task(ctx);
}

static efw_status_t module_stop(void *ctx)
{
    (void)ctx;
    ++module_stop_calls;
    return EFW_OK;
}

static int scheduler_tick_worker(void *arg)
{
    (void)arg;
    return efw_scheduler_tick(10u) == EFW_OK ? 0 : 1;
}

static int worker(void *arg)
{
    (void)arg;
    for (uint32_t i = 0u; i < ITERATIONS; ++i) {
        efw_platform_critical_state_t state = efw_platform_critical_enter();
        uint32_t current = protected_counter;
        thrd_yield();
        protected_counter = current + 1u;
        efw_platform_critical_exit(state);
    }
    return 0;
}

static void scheduler_stress_fail(void)
{
    atomic_store_explicit(&scheduler_stress_failed, true, memory_order_release);
}

static bool scheduler_stress_status_allowed(efw_status_t status,
                                            bool handle_can_be_stale)
{
    if (status == EFW_OK || status == EFW_ERR_NOT_READY) return true;
    return handle_can_be_stale && status == EFW_ERR_INVALID_HANDLE;
}

static efw_status_t stress_scheduler_task(void *ctx)
{
    (void)ctx;
    atomic_fetch_add_explicit(&scheduler_stress_callback_runs, 1u,
                              memory_order_relaxed);
    thrd_yield();
    return EFW_OK;
}

typedef struct {
    efw_scheduler_handle_t handle;
    const char *name;
} scheduler_stress_context_t;

static int scheduler_stress_tick_worker(void *arg)
{
    const scheduler_stress_context_t *context =
        (const scheduler_stress_context_t *)arg;
    (void)context;
    for (uint32_t i = 0u; i < SCHEDULER_STRESS_ITERATIONS; ++i) {
        efw_status_t status = efw_scheduler_tick(1u);
        if (!scheduler_stress_status_allowed(status, false)) {
            scheduler_stress_fail();
        }
        thrd_yield();
    }
    return 0;
}

static int scheduler_stress_release_worker(void *arg)
{
    const scheduler_stress_context_t *context =
        (const scheduler_stress_context_t *)arg;
    for (uint32_t i = 0u; i < SCHEDULER_STRESS_ITERATIONS; ++i) {
        efw_status_t status = efw_scheduler_request_release(context->handle);
        if (!scheduler_stress_status_allowed(status, true)) {
            scheduler_stress_fail();
        }
        thrd_yield();
    }
    return 0;
}

static int scheduler_stress_control_worker(void *arg)
{
    const scheduler_stress_context_t *context =
        (const scheduler_stress_context_t *)arg;
    efw_status_t unregister_status = EFW_ERR_NOT_READY;

    for (uint32_t i = 0u; i < SCHEDULER_STRESS_ITERATIONS; ++i) {
        efw_status_t status = efw_scheduler_pause_handle(context->handle);
        if (!scheduler_stress_status_allowed(status, true)) {
            scheduler_stress_fail();
        }
        status = efw_scheduler_resume_handle(context->handle);
        if (!scheduler_stress_status_allowed(status, true)) {
            scheduler_stress_fail();
        }
        thrd_yield();
    }

    for (uint32_t i = 0u; i < SCHEDULER_STRESS_UNREGISTER_ATTEMPTS; ++i) {
        unregister_status = efw_scheduler_unregister(context->name);
        if (unregister_status == EFW_OK) break;
        if (unregister_status != EFW_ERR_NOT_READY) {
            scheduler_stress_fail();
            break;
        }
        thrd_yield();
    }
    if (unregister_status != EFW_OK) scheduler_stress_fail();
    return 0;
}

typedef struct {
    uint32_t producer_id;
} event_stress_producer_context_t;

typedef struct {
    uint32_t producer_id;
    uint32_t sequence;
    uint32_t inverse;
} event_stress_payload_t;

static void event_stress_fail(void)
{
    atomic_store_explicit(&event_stress_failed, true, memory_order_release);
}

static void event_stress_callback(uint16_t topic_id,
                                  const void *data,
                                  uint16_t size,
                                  void *user)
{
    const event_stress_payload_t *payload =
        (const event_stress_payload_t *)data;
    (void)user;
    if (topic_id != EVENT_STRESS_TOPIC_ID ||
        size != sizeof(event_stress_payload_t) || !payload ||
        payload->producer_id >= EVENT_STRESS_PRODUCER_COUNT ||
        payload->sequence >= EVENT_STRESS_MESSAGE_COUNT ||
        payload->inverse != ~(payload->producer_id ^ payload->sequence) ||
        event_stress_seen[payload->producer_id][payload->sequence] != 0u) {
        event_stress_fail();
        return;
    }
    event_stress_seen[payload->producer_id][payload->sequence] = 1u;
    atomic_fetch_add_explicit(&event_stress_consumed, 1u, memory_order_relaxed);
}

static int event_stress_producer(void *arg)
{
    const event_stress_producer_context_t *context =
        (const event_stress_producer_context_t *)arg;
    for (uint32_t sequence = 0u;
         sequence < EVENT_STRESS_MESSAGE_COUNT;
         ++sequence) {
        event_stress_payload_t payload = {
            context->producer_id,
            sequence,
            ~(context->producer_id ^ sequence)
        };
        efw_status_t status;
        do {
            if (atomic_load_explicit(&event_stress_failed, memory_order_acquire)) {
                (void)atomic_fetch_add_explicit(&event_stress_producers_done, 1u,
                                                memory_order_release);
                return 0;
            }
            status = efw_event_queue_post(EVENT_STRESS_TOPIC_ID,
                                          &payload, sizeof(payload));
            if (status == EFW_ERR_FULL) thrd_yield();
        } while (status == EFW_ERR_FULL);
        if (status != EFW_OK) {
            event_stress_fail();
            (void)atomic_fetch_add_explicit(&event_stress_producers_done, 1u,
                                            memory_order_release);
            return 0;
        }
    }
    (void)atomic_fetch_add_explicit(&event_stress_producers_done, 1u,
                                    memory_order_release);
    return 0;
}

static int event_stress_consumer(void *arg)
{
    (void)arg;
    while (!atomic_load_explicit(&event_stress_failed, memory_order_acquire)) {
        uint32_t producers_done = atomic_load_explicit(
            &event_stress_producers_done, memory_order_acquire);
        efw_status_t status = efw_event_queue_process_owned(
            &event_stress_consumer_owner);
        if (status != EFW_OK) {
            event_stress_fail();
            return 0;
        }
        if (producers_done == EVENT_STRESS_PRODUCER_COUNT &&
            efw_event_queue_count() == 0u) {
            return 0;
        }
        thrd_yield();
    }
    return 0;
}

int main(void)
{
    thrd_t threads[WORKER_COUNT];

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    {
        efw_platform_critical_state_t outer = efw_platform_critical_enter();
        efw_platform_critical_state_t inner = efw_platform_critical_enter();
        CHECK(efw_platform_host_critical_depth() == 2u);
        efw_platform_critical_exit(inner);
        CHECK(efw_platform_host_critical_depth() == 1u);
        efw_platform_critical_exit(outer);
    }
    CHECK(efw_platform_host_critical_depth() == 0u);

    for (uint32_t i = 0u; i < WORKER_COUNT; ++i) {
        CHECK(thrd_create(&threads[i], worker, 0) == thrd_success);
    }
    for (uint32_t i = 0u; i < WORKER_COUNT; ++i) {
        int result = 1;
        CHECK(thrd_join(threads[i], &result) == thrd_success);
        CHECK(result == 0);
    }
    CHECK(protected_counter == (uint32_t)WORKER_COUNT * ITERATIONS);

    /* A running callback owns the Scheduler writer boundary. */
    {
        static const efw_scheduler_task_descriptor_t blocking_task = {
            .name = "concurrent_blocking_task",
            .fn = blocking_scheduler_task,
            .ctx = 0,
            .config = {
                .period_ms = 10u,
                .deadline_ms = 0u,
                .budget_us = 0u,
                .criticality = EFW_MODULE_CRITICALITY_NORMAL,
                .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
                .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
            }
        };
        static const efw_scheduler_task_descriptor_t probe_task = {
            .name = "concurrent_probe_task",
            .fn = blocking_scheduler_task,
            .ctx = 0,
            .config = {
                .period_ms = 10u,
                .deadline_ms = 0u,
                .budget_us = 0u,
                .criticality = EFW_MODULE_CRITICALITY_NORMAL,
                .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
                .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
            }
        };
        efw_scheduler_handle_t blocking_handle;
        thrd_t tick_thread;
        int tick_result = 1;
        int failure = 0;
        bool entered = false;

        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_host_init() == EFW_OK);
        atomic_init(&scheduler_callback_entered, false);
        atomic_init(&scheduler_callback_release, false);
        scheduler_callback_runs = 0u;
        CHECK(efw_scheduler_register_descriptor(&blocking_task) == EFW_OK);
        CHECK(efw_scheduler_get_handle(blocking_task.name, &blocking_handle) == EFW_OK);
        CHECK(thrd_create(&tick_thread, scheduler_tick_worker, 0) == thrd_success);
        for (uint32_t i = 0u; i < 1000000u; ++i) {
            if (atomic_load_explicit(&scheduler_callback_entered, memory_order_acquire)) {
                entered = true;
                break;
            }
            thrd_yield();
        }
        if (!entered) {
            atomic_store_explicit(&scheduler_callback_release, true, memory_order_release);
            (void)thrd_join(tick_thread, &tick_result);
            return 1;
        }

        if (efw_scheduler_register_descriptor(&probe_task) != EFW_ERR_NOT_READY) failure = 1;
        if (efw_scheduler_pause(blocking_task.name) != EFW_ERR_NOT_READY) failure = 1;
        if (efw_scheduler_resume(blocking_task.name) != EFW_ERR_NOT_READY) failure = 1;
        if (efw_scheduler_unregister(blocking_task.name) != EFW_ERR_NOT_READY) failure = 1;
        if (efw_scheduler_request_release(blocking_handle) != EFW_OK) failure = 1;

        atomic_store_explicit(&scheduler_callback_release, true, memory_order_release);
        if (thrd_join(tick_thread, &tick_result) != thrd_success || tick_result != 0) {
            failure = 1;
        }
        if (efw_scheduler_register_descriptor(&probe_task) != EFW_OK) failure = 1;
        if (efw_scheduler_tick(0u) != EFW_OK) failure = 1;
        if (scheduler_callback_runs != 2u) failure = 1;
        CHECK(failure == 0);
    }

    /* A Module stop must not bypass an in-flight Scheduler-owned poll. */
    {
        static const efw_module_ops_t module = {
            "concurrent_module", EFW_MODULE_APP, 0u, 0,
            0, 0, module_stop, blocking_module_poll, { .period_ms = 10u }, 0
        };
        efw_scheduler_handle_t module_task_handle;
        const efw_scheduler_slot_t *module_task_slot;
        efw_module_lifecycle_state_t module_state;
        thrd_t tick_thread;
        efw_module_handle_t module_handle;
        int tick_result = 1;
        int failure = 0;
        bool entered = false;

        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_host_init() == EFW_OK);
        CHECK(efw_module_register(&module) == EFW_OK);
        CHECK(efw_module_get_handle(module.name, &module_handle) == EFW_OK);
        CHECK(efw_module_init(module.name) == EFW_OK);
        CHECK(efw_module_register_scheduler_task(module.name, 0,
                                                  &module_task_handle) == EFW_OK);
        CHECK(efw_module_start(module.name) == EFW_OK);
        atomic_init(&scheduler_callback_entered, false);
        atomic_init(&scheduler_callback_release, false);
        scheduler_callback_runs = 0u;
        module_stop_calls = 0u;
        CHECK(thrd_create(&tick_thread, scheduler_tick_worker, 0) == thrd_success);
        for (uint32_t i = 0u; i < 1000000u; ++i) {
            if (atomic_load_explicit(&scheduler_callback_entered, memory_order_acquire)) {
                entered = true;
                break;
            }
            thrd_yield();
        }
        if (!entered) {
            atomic_store_explicit(&scheduler_callback_release, true, memory_order_release);
            (void)thrd_join(tick_thread, &tick_result);
            return 1;
        }

        if (efw_module_stop(module.name) != EFW_ERR_NOT_READY) failure = 1;
        if (module_stop_calls != 0u) failure = 1;
        if (efw_module_get_state_handle(module_handle, &module_state) != EFW_OK ||
            module_state != EFW_MODULE_STATE_STARTED) failure = 1;

        atomic_store_explicit(&scheduler_callback_release, true, memory_order_release);
        if (thrd_join(tick_thread, &tick_result) != thrd_success || tick_result != 0) {
            failure = 1;
        }
        if (efw_module_stop(module.name) != EFW_OK) failure = 1;
        if (module_stop_calls != 1u) failure = 1;
        if (efw_scheduler_get_by_handle(module_task_handle, &module_task_slot) != EFW_OK ||
            module_task_slot->active != 0u) failure = 1;
        CHECK(failure == 0);
    }

    /* Interleave tick, release, pause/resume, and unregister on one handle. */
    {
        static const efw_scheduler_task_descriptor_t stress_task = {
            .name = "concurrent_stress_task",
            .fn = stress_scheduler_task,
            .ctx = 0,
            .config = {
                .period_ms = 1u,
                .deadline_ms = 0u,
                .budget_us = 0u,
                .criticality = EFW_MODULE_CRITICALITY_NORMAL,
                .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
                .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
            }
        };
        scheduler_stress_context_t context;
        thrd_t tick_thread;
        thrd_t release_thread;
        thrd_t control_thread;
        int tick_result = 1;
        int release_result = 1;
        int control_result = 1;

        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_host_init() == EFW_OK);
        atomic_init(&scheduler_stress_failed, false);
        atomic_init(&scheduler_stress_callback_runs, 0u);
        CHECK(efw_scheduler_register_descriptor(&stress_task) == EFW_OK);
        CHECK(efw_scheduler_get_handle(stress_task.name, &context.handle) == EFW_OK);
        context.name = stress_task.name;
        CHECK(efw_scheduler_tick(1u) == EFW_OK);
        CHECK(atomic_load_explicit(&scheduler_stress_callback_runs,
                                   memory_order_relaxed) == 1u);

        CHECK(thrd_create(&tick_thread, scheduler_stress_tick_worker, &context) ==
              thrd_success);
        CHECK(thrd_create(&release_thread, scheduler_stress_release_worker, &context) ==
              thrd_success);
        CHECK(thrd_create(&control_thread, scheduler_stress_control_worker, &context) ==
              thrd_success);
        CHECK(thrd_join(tick_thread, &tick_result) == thrd_success);
        CHECK(thrd_join(release_thread, &release_result) == thrd_success);
        CHECK(thrd_join(control_thread, &control_result) == thrd_success);
        CHECK(tick_result == 0);
        CHECK(release_result == 0);
        CHECK(control_result == 0);
        CHECK(!atomic_load_explicit(&scheduler_stress_failed, memory_order_acquire));
        CHECK(atomic_load_explicit(&scheduler_stress_callback_runs,
                                   memory_order_relaxed) >= 1u);
        CHECK(efw_scheduler_task_count() == 0u);
        CHECK(efw_scheduler_request_release(context.handle) == EFW_ERR_INVALID_HANDLE);
        CHECK(efw_scheduler_pause_handle(context.handle) == EFW_ERR_INVALID_HANDLE);
        CHECK(efw_scheduler_resume_handle(context.handle) == EFW_ERR_INVALID_HANDLE);
    }

    /* Event queue ownership is multiple-producer/single-consumer only. */
    {
        event_stress_producer_context_t producer_contexts[
            EVENT_STRESS_PRODUCER_COUNT] = { { 0u }, { 1u } };
        thrd_t producer_threads[EVENT_STRESS_PRODUCER_COUNT];
        thrd_t consumer_thread;
        int producer_results[EVENT_STRESS_PRODUCER_COUNT] = { 1, 1 };
        int consumer_result = 1;
        efw_event_queue_stats_t stats;

        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_host_init() == EFW_OK);
        memset(event_stress_seen, 0, sizeof(event_stress_seen));
        atomic_init(&event_stress_failed, false);
        atomic_init(&event_stress_producers_done, 0u);
        atomic_init(&event_stress_consumed, 0u);
        CHECK(efw_event_queue_init_owned(&event_stress_consumer_owner) == EFW_OK);
        CHECK(efw_topic_subscribe(EVENT_STRESS_TOPIC_ID,
                                  event_stress_callback, 0) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
        CHECK(efw_event_queue_process() == EFW_ERR_INVALID);
        CHECK(efw_event_queue_process_owned(&event_stress_wrong_consumer_owner) ==
              EFW_ERR_INVALID);

        CHECK(thrd_create(&consumer_thread, event_stress_consumer, 0) ==
              thrd_success);
        for (uint32_t i = 0u; i < EVENT_STRESS_PRODUCER_COUNT; ++i) {
            CHECK(thrd_create(&producer_threads[i], event_stress_producer,
                              &producer_contexts[i]) == thrd_success);
        }
        CHECK(thrd_join(producer_threads[0], &producer_results[0]) == thrd_success);
        CHECK(thrd_join(producer_threads[1], &producer_results[1]) == thrd_success);
        CHECK(thrd_join(consumer_thread, &consumer_result) == thrd_success);
        CHECK(producer_results[0] == 0 && producer_results[1] == 0);
        CHECK(consumer_result == 0);
        CHECK(!atomic_load_explicit(&event_stress_failed, memory_order_acquire));
        CHECK(atomic_load_explicit(&event_stress_producers_done,
                                   memory_order_acquire) ==
              EVENT_STRESS_PRODUCER_COUNT);
        CHECK(atomic_load_explicit(&event_stress_consumed,
                                   memory_order_relaxed) ==
              EVENT_STRESS_PRODUCER_COUNT * EVENT_STRESS_MESSAGE_COUNT);
        CHECK(efw_event_queue_count() == 0u);
        CHECK(efw_event_queue_get_stats(&stats) == EFW_OK);
        CHECK(stats.posted_count ==
              EVENT_STRESS_PRODUCER_COUNT * EVENT_STRESS_MESSAGE_COUNT);
        CHECK(stats.processed_count == stats.posted_count);
        CHECK(stats.high_watermark > 0u &&
              stats.high_watermark <= EFW_EVENT_QUEUE_CAPACITY);
    }
    return 0;
}
