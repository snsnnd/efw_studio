#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/registry.h"
#include "internal/io_internal.h"
#include "internal/device_internal.h"
#include "internal/compute_internal.h"
#include "efw/compute.h"
#include "internal/scheduler.h"
#include "efw/devices.h"
#include "efw/io.h"
#include "efw/platform/host.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t fake_time_ms;
static uint32_t fake_time_reads;
static uint32_t task_runs;
static uint8_t invoke_nested_tick;
static efw_status_t nested_tick_status;
static uint8_t attempt_table_mutation;
static efw_status_t nested_pause_status;
static efw_status_t nested_unregister_status;
static uint32_t trace_runs;
static uint32_t replacement_trace_runs;
static uint8_t attempt_trace_replace;
static uint32_t event_callback_runs;
static uint32_t topic_zero_runs;
static uint32_t dispatch_runs;
static efw_status_t nested_process_status;
static efw_status_t nested_topic_status;
static uint8_t event_consumer_owner;
static uint32_t comm_close_runs;
static uint32_t scheduler_enumerate_runs;
static efw_status_t enumerate_pause_status;
static efw_status_t enumerate_unregister_status;
static efw_status_t enumerate_tick_status;

static efw_status_t io_init(void *ctx)
{
    (void)ctx;
    return EFW_OK;
}

static efw_status_t io_read(void *ctx, void *buf, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

static efw_status_t io_write(void *ctx, const void *buf, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

static efw_status_t comm_send(void *ctx, const uint8_t *data, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

static efw_status_t comm_recv(void *ctx, uint8_t *data, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

static efw_status_t sensor_read(void *ctx, void *out, uint16_t out_size)
{
    (void)ctx;
    (void)out;
    (void)out_size;
    return EFW_OK;
}

static efw_status_t actuator_write(void *ctx, const void *command, uint16_t size)
{
    (void)ctx;
    (void)command;
    (void)size;
    return EFW_OK;
}

static efw_status_t algorithm_run(void *ctx, const void *in, uint16_t in_size,
                                  void *out, uint16_t out_size)
{
    (void)ctx;
    (void)in;
    (void)in_size;
    (void)out;
    (void)out_size;
    return EFW_OK;
}

static efw_status_t io_ioctl(void *ctx, uint32_t cmd, void *arg)
{
    (void)ctx;
    (void)cmd;
    (void)arg;
    return EFW_OK;
}

static efw_status_t comm_close(void *ctx)
{
    (void)ctx;
    ++comm_close_runs;
    return EFW_OK;
}

static uint32_t fake_time(void *user)
{
    (void)user;
    ++fake_time_reads;
    return fake_time_ms;
}

static efw_status_t count_task(void *ctx)
{
    uint32_t *runs = (uint32_t *)ctx;
    ++(*runs);
    if (invoke_nested_tick) {
        invoke_nested_tick = 0u;
        nested_tick_status = efw_scheduler_tick(0u);
    }
    if (attempt_table_mutation) {
        attempt_table_mutation = 0u;
        nested_pause_status = efw_scheduler_pause("wrap_task");
        nested_unregister_status = efw_scheduler_unregister("wrap_task");
    }
    return EFW_OK;
}

static void replacement_trace_callback(const char *event,
                                       const efw_scheduler_slot_t *slot,
                                       efw_status_t status,
                                       uint32_t now_ms,
                                       void *user);

static void trace_callback(const char *event, const efw_scheduler_slot_t *slot,
                           efw_status_t status, uint32_t now_ms, void *user)
{
    (void)event;
    (void)slot;
    (void)status;
    (void)now_ms;
    (void)user;
    ++trace_runs;
    if (attempt_trace_replace) {
        attempt_trace_replace = 0u;
        efw_scheduler_set_trace_callback(replacement_trace_callback, 0);
    }
}

static void replacement_trace_callback(const char *event,
                                       const efw_scheduler_slot_t *slot,
                                       efw_status_t status,
                                       uint32_t now_ms,
                                       void *user)
{
    (void)event;
    (void)slot;
    (void)status;
    (void)now_ms;
    (void)user;
    ++replacement_trace_runs;
}

static void scheduler_enumerate_callback(const efw_scheduler_slot_t *slot,
                                         void *user)
{
    (void)user;
    ++scheduler_enumerate_runs;
    enumerate_pause_status = efw_scheduler_pause(slot->def.name);
    enumerate_unregister_status = efw_scheduler_unregister(slot->def.name);
    enumerate_tick_status = efw_scheduler_tick(0u);
}

static void repost_event(uint16_t topic_id, const void *data, uint16_t size, void *user)
{
    uint8_t followup = 9u;
    (void)topic_id;
    (void)data;
    (void)size;
    (void)user;
    ++event_callback_runs;
    if (event_callback_runs == 1u) {
        nested_process_status = efw_event_queue_process_owned(&event_consumer_owner);
        nested_topic_status = efw_topic_publish(2u, &followup, sizeof(followup));
        (void)efw_event_queue_post(2u, &followup, sizeof(followup));
    }
}

static void topic_zero_callback(uint16_t topic_id, const void *data, uint16_t size, void *user)
{
    (void)topic_id;
    (void)data;
    (void)size;
    (void)user;
    ++topic_zero_runs;
}

static void dispatch_event(const char *event_name, uint16_t topic_id,
                           const void *data, uint16_t size)
{
    (void)topic_id;
    (void)data;
    (void)size;
    if (event_name && event_name[0] == 'n') ++dispatch_runs;
}

int main(void)
{
    static const efw_scheduler_task_descriptor_t init_order_task = {
        .name = "init_order_task",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t wrap_task = {
        .name = "wrap_task",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_hal_ops_t first_hal = {
    .base = { "first_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    0u,
    io_init,
    io_read,
    io_write,
    io_ioctl,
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
    static const efw_hal_ops_t invalid_hal = {
    .base = { "invalid_hal", EFW_IO_KIND_HAL, 0 },
    (efw_hal_type_t)-1,
    0u,
    0,
    0,
    0,
    0,
    0
};
    static const efw_scheduler_task_descriptor_t empty_name_task = {
        .name = "",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t invalid_callback_policy_task = {
        .name = "invalid_callback_policy",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = 3u
        }
    };
    static const efw_hal_ops_t *hal_pool[1];
    static const efw_comm_ops_t comm = {
    { "comm", EFW_IO_KIND_COMM, 0 },
    EFW_COMM_UART,
    "first_hal",
    0,
    comm_close,
    comm_send,
    comm_recv
};
    static const efw_comm_ops_t invalid_comm = {
    { "invalid_comm", EFW_IO_KIND_COMM, 0 },
    (efw_comm_type_t)-1,
    0,
    0,
    0,
    comm_send,
    comm_recv
};
    static efw_sensor_ops_t sensor = {
        { .name = "sensor", .kind = EFW_DEVICE_KIND_SENSOR, .init = io_init },
        EFW_SENSOR_CUSTOM, 1u, sensor_read
    };
    static const efw_sensor_ops_t invalid_sensor = {
        { .name = "invalid_sensor", .kind = EFW_DEVICE_KIND_SENSOR },
        (efw_sensor_type_t)-1, 1u, sensor_read
    };
    static const efw_actuator_ops_t invalid_actuator = {
        .base = { .name = "invalid_actuator", .kind = EFW_DEVICE_KIND_ACTUATOR },
        .type = (efw_actuator_type_t)-1,
        .write = actuator_write
    };
    static const efw_algo_ops_t invalid_algo = {
        .base = { .name = "invalid_algo", .kind = EFW_COMPUTE_KIND_ALGORITHM,
                  .run = algorithm_run },
        .type = (efw_algo_type_t)-1
    };
    static const efw_module_ops_t invalid_module = {
        .name = "invalid_module",
        .type = (efw_module_type_t)-1
    };
    static const efw_hal_ops_t *oversized_hal_pool[EFW_MAX_HALS + 1u];
    const efw_scheduler_slot_t *slot;
    efw_scheduler_handle_t wrap_handle;
    efw_hal_handle_t hal_handle;
    efw_comm_handle_t comm_handle;
    efw_sensor_handle_t sensor_handle;
    uint8_t event_value = 7u;
    uint8_t wrong_event_consumer_owner;
    char invalid_event_name[EFW_EVENT_NAME_MAX_LEN];

    CHECK(!efw_name_eq(0, 0));
    CHECK(!efw_name_eq(0, "name"));
    CHECK(efw_name_eq("name", "name"));

    /* A time provider installed before first registration must survive init. */
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_CONFIGURING) == EFW_OK);
    CHECK(efw_scheduler_set_time_providers(fake_time, 0, 0) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&empty_name_task) == EFW_ERR_RANGE);
    CHECK(efw_scheduler_register_descriptor(&invalid_callback_policy_task) == EFW_ERR_RANGE);
    fake_time_ms = 100u;
    fake_time_reads = 0u;
    task_runs = 0u;
    CHECK(efw_scheduler_register_descriptor(&init_order_task) == EFW_OK);
    CHECK(efw_scheduler_get("init_order_task", &slot) == EFW_OK);
    CHECK(slot->next_release_ms == 110u);
    fake_time_ms = 110u;
    fake_time_reads = 0u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 1u);
    CHECK(fake_time_reads == 1u);

    CHECK(efw_hal_register(&first_hal) == EFW_ERR_NOT_READY);
    efw_scheduler_set_trace_callback(trace_callback, 0);
    trace_runs = 0u;
    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_hal_register(&invalid_hal) == EFW_ERR_INVALID);
    CHECK(efw_comm_register(&invalid_comm) == EFW_ERR_INVALID);
    CHECK(efw_sensor_register(&invalid_sensor) == EFW_ERR_INVALID);
    CHECK(efw_actuator_register(&invalid_actuator) == EFW_ERR_INVALID);
    CHECK(efw_algo_register(&invalid_algo) == EFW_ERR_INVALID);
    CHECK(efw_module_register(&invalid_module) == EFW_ERR_INVALID);
    CHECK(efw_platform_host_init() == EFW_OK);
    efw_platform_host_set_isr(true);
    CHECK(efw_scheduler_register_descriptor(&wrap_task) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_set_time_providers(fake_time, 0, 0) == EFW_ERR_INVALID_STATE);
    efw_platform_host_set_isr(false);
    CHECK(efw_scheduler_set_time_providers(fake_time, 0, 0) == EFW_OK);
    fake_time_ms = UINT32_MAX - 5u;
    task_runs = 0u;
    CHECK(efw_scheduler_register_descriptor(&wrap_task) == EFW_OK);
    CHECK(efw_scheduler_get("wrap_task", &slot) == EFW_OK);
    CHECK(efw_scheduler_get_handle("wrap_task", &wrap_handle) == EFW_OK);
    CHECK(slot->next_release_ms == 4u);
    fake_time_ms = UINT32_MAX - 1u;
    fake_time_reads = 0u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 0u);
    CHECK(fake_time_reads == 1u);
    CHECK(efw_platform_host_init() == EFW_OK);
    efw_platform_host_set_isr(true);
    CHECK(efw_scheduler_request_release(wrap_handle) == EFW_OK);
    CHECK(task_runs == 0u);
    CHECK(efw_platform_host_critical_depth() == 0u);
    CHECK(efw_platform_host_barrier_count() == 1u);
    CHECK(efw_scheduler_pause_handle(wrap_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_resume_handle(wrap_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_get_by_handle(wrap_handle, &slot) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_task_count() == 0u);
    fake_time_ms = 4u;
    attempt_table_mutation = 1u;
    invoke_nested_tick = 1u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 1u);
    CHECK(fake_time_reads == 2u);
    CHECK(nested_tick_status == EFW_ERR_NOT_READY);
    CHECK(nested_pause_status == EFW_ERR_NOT_READY);
    CHECK(nested_unregister_status == EFW_ERR_NOT_READY);
    CHECK(trace_runs == 0u);
    CHECK(efw_scheduler_request_release(0u) == EFW_ERR_INVALID_HANDLE);
    efw_platform_host_set_isr(false);

    trace_runs = 0u;
    replacement_trace_runs = 0u;
    attempt_trace_replace = 1u;
    efw_scheduler_set_trace_callback(trace_callback, 0);
    fake_time_ms = 14u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(trace_runs == 2u);
    CHECK(replacement_trace_runs == 0u);

    CHECK(efw_scheduler_unregister("wrap_task") == EFW_OK);
    CHECK(efw_scheduler_request_release(wrap_handle) == EFW_ERR_INVALID_HANDLE);

    /* Absolute release anchors execute once per tick; late periods are
     * accounted for rather than replayed, and an external release is a
     * bounded one-shot pending flag. */
    task_runs = 0u;
    trace_runs = 0u;
    efw_scheduler_set_trace_callback(0, 0);
    fake_time_ms = 14u;
    CHECK(efw_scheduler_register_descriptor(&wrap_task) == EFW_OK);
    CHECK(efw_scheduler_get_handle("wrap_task", &wrap_handle) == EFW_OK);
    scheduler_enumerate_runs = 0u;
    enumerate_pause_status = EFW_OK;
    enumerate_unregister_status = EFW_OK;
    enumerate_tick_status = EFW_OK;
    efw_scheduler_enumerate(scheduler_enumerate_callback, 0);
    CHECK(scheduler_enumerate_runs == 1u);
    CHECK(enumerate_pause_status == EFW_ERR_NOT_READY);
    CHECK(enumerate_unregister_status == EFW_ERR_NOT_READY);
    CHECK(enumerate_tick_status == EFW_ERR_NOT_READY);
    CHECK(efw_scheduler_task_count() == 1u);
    fake_time_ms = 49u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 1u);
    CHECK(efw_scheduler_get("wrap_task", &slot) == EFW_OK);
    CHECK(slot->missed_releases == 2u && slot->next_release_ms == 54u);
    fake_time_ms = 53u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 1u);
    fake_time_ms = 54u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 2u);
    CHECK(efw_scheduler_request_release(wrap_handle) == EFW_OK);
    fake_time_ms = 55u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 3u);
    CHECK(efw_scheduler_get("wrap_task", &slot) == EFW_OK);
    CHECK(slot->last_start_lateness_ms == 0u && slot->next_release_ms == 65u);

    efw_platform_host_set_isr(false);
    CHECK(efw_event_queue_init_owned(&event_consumer_owner) == EFW_OK);
    CHECK(efw_event_queue_post_named(1u, "", &event_value, sizeof(event_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_topic_subscribe(2u, repost_event, 0) == EFW_OK);
    CHECK(efw_topic_subscribe(0u, topic_zero_callback, 0) == EFW_OK);
    CHECK(efw_hal_registry_init_pool(oversized_hal_pool, EFW_MAX_HALS + 1u) == EFW_ERR_RANGE);
    CHECK(efw_hal_registry_init_pool(hal_pool, 1u) == EFW_OK);
    CHECK(efw_hal_register(&first_hal) == EFW_OK);
    CHECK(efw_hal_get_handle(first_hal.base.name, &hal_handle) == EFW_OK);
    CHECK(efw_hal_register(&first_hal) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_hal_register(&second_hal) == EFW_ERR_FULL);
    CHECK(efw_comm_register(&comm) == EFW_OK);
    CHECK(efw_comm_get_handle(comm.base.name, &comm_handle) == EFW_OK);
    sensor.base.io = efw_io_handle_from_comm(comm_handle);
    CHECK(efw_sensor_register(&sensor) == EFW_OK);
    CHECK(efw_sensor_get_handle(sensor.base.name, &sensor_handle) == EFW_OK);
    CHECK(efw_comm_unregister("comm") == EFW_ERR_BUSY);
    CHECK(efw_hal_unregister("first_hal") == EFW_ERR_BUSY);
    CHECK(efw_event_queue_post(1u, &event_value, sizeof(event_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_process() == EFW_ERR_INVALID_STATE);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_event_queue_init() == EFW_ERR_FROZEN);
    CHECK(efw_hal_register(&second_hal) == EFW_ERR_FROZEN);
    CHECK(efw_hal_registry_init_pool(hal_pool, 1u) == EFW_ERR_FROZEN);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_event_queue_post_isr(1u, &event_value, sizeof(event_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_post_named(1u, "", &event_value, sizeof(event_value)) == EFW_ERR_INVALID);
    CHECK(efw_event_queue_process() == EFW_ERR_INVALID);
    CHECK(efw_event_queue_process_owned(&wrong_event_consumer_owner) == EFW_ERR_INVALID);
    efw_platform_host_set_isr(true);
    CHECK(efw_event_queue_post_isr(1u, &event_value, sizeof(event_value)) == EFW_OK);
    CHECK(efw_topic_publish(2u, &event_value, sizeof(event_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_count() == 0u);
    efw_platform_host_set_isr(false);
    CHECK(efw_event_queue_process_owned(&event_consumer_owner) == EFW_OK);
    CHECK(efw_event_queue_count() == 0u);
    CHECK(efw_event_queue_post(0u, &event_value, sizeof(event_value)) == EFW_OK);
    CHECK(efw_event_queue_process_owned(&event_consumer_owner) == EFW_OK);
    CHECK(topic_zero_runs == 1u);
    event_callback_runs = 0u;
    CHECK(efw_event_queue_post(2u, &event_value, sizeof(event_value)) == EFW_OK);
    CHECK(efw_event_queue_process_owned(&event_consumer_owner) == EFW_OK);
    CHECK(event_callback_runs == 1u);
    CHECK(efw_event_queue_count() == 1u);
    CHECK(efw_event_queue_process_owned(&event_consumer_owner) == EFW_OK);
    CHECK(event_callback_runs == 2u);
    CHECK(efw_event_queue_count() == 0u);
    CHECK(nested_process_status == EFW_ERR_NOT_READY);
    CHECK(nested_topic_status == EFW_ERR_NOT_READY);
    efw_event_queue_stats_t stats;
    CHECK(efw_event_queue_get_stats(&stats) == EFW_OK);
    CHECK(stats.posted_count == 4u && stats.processed_count == 4u);
    CHECK(stats.dropped_count == 0u && stats.high_watermark == 1u);
    dispatch_runs = 0u;
    CHECK(efw_event_queue_post_named(3u, "named", &event_value,
                                     sizeof(event_value)) == EFW_OK);
    CHECK(efw_event_queue_process_ex(dispatch_event) == EFW_ERR_INVALID);
    CHECK(efw_event_queue_process_ex_owned(&wrong_event_consumer_owner,
                                           dispatch_event) == EFW_ERR_INVALID);
    CHECK(efw_event_queue_process_ex_owned(&event_consumer_owner,
                                           dispatch_event) == EFW_OK);
    CHECK(dispatch_runs == 1u);
    for (uint16_t i = 0u; i < EFW_EVENT_NAME_MAX_LEN; ++i) {
        invalid_event_name[i] = 'x';
    }
    CHECK(efw_event_queue_post_named(1u, invalid_event_name,
                                     &event_value, sizeof(event_value)) == EFW_ERR_RANGE);
    for (uint8_t i = 0u; i < EFW_EVENT_QUEUE_CAPACITY; ++i) {
        CHECK(efw_event_queue_post(1u, &event_value, sizeof(event_value)) == EFW_OK);
    }
    CHECK(efw_event_queue_count() == EFW_EVENT_QUEUE_CAPACITY);
    CHECK(efw_event_queue_post(1u, &event_value, sizeof(event_value)) == EFW_ERR_FULL);
    CHECK(efw_event_queue_get_stats(&stats) == EFW_OK);
    CHECK(stats.posted_count == 13u && stats.processed_count == 5u);
    CHECK(stats.dropped_count == 1u && stats.high_watermark == EFW_EVENT_QUEUE_CAPACITY);
    CHECK(efw_event_queue_post(1u, 0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_topic_publish(2u, 0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_event_queue_post(1u, &event_value, EFW_EVENT_ITEM_MAX_SIZE + 1u) == EFW_ERR_RANGE);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_scheduler_request_release(wrap_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_tick(0u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_post(1u, &event_value, sizeof(event_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_process_owned(&event_consumer_owner) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_init() == EFW_ERR_FROZEN);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_scheduler_request_release(wrap_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_tick(0u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_pause_handle(wrap_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_scheduler_resume_handle(wrap_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_post(1u, &event_value, sizeof(event_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_process_owned(&event_consumer_owner) == EFW_ERR_INVALID_STATE);
    CHECK(efw_hal_init_device_handle(hal_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_hal_read_handle(hal_handle, &event_value, sizeof(event_value), 0) == EFW_ERR_INVALID_STATE);
    CHECK(efw_hal_write_handle(hal_handle, &event_value, sizeof(event_value), 0) == EFW_ERR_INVALID_STATE);
    CHECK(efw_hal_ioctl_handle(hal_handle, 0u, 0) == EFW_ERR_INVALID_STATE);
    CHECK(efw_comm_open_handle(comm_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_comm_send_handle(comm_handle, &event_value, sizeof(event_value), 0) == EFW_ERR_INVALID_STATE);
    CHECK(efw_comm_recv_handle(comm_handle, &event_value, sizeof(event_value), 0) == EFW_ERR_INVALID_STATE);
    CHECK(efw_comm_close_handle(comm_handle) == EFW_OK);
    CHECK(comm_close_runs == 1u);
    CHECK(efw_sensor_init_device_handle(sensor_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_sensor_read_handle(sensor_handle, &event_value, sizeof(event_value)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_event_queue_count() == EFW_EVENT_QUEUE_CAPACITY);
    CHECK(efw_event_queue_get_stats(&stats) == EFW_OK);
    return 0;
}
