#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/io_internal.h"
#include "efw/compute.h"
#include "internal/scheduler.h"
#include "efw/devices.h"
#include "efw/io.h"
#include "efw/logic.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t hal_calls;
static uint32_t comm_calls;
static uint32_t sensor_calls;
static uint32_t actuator_calls;
static uint32_t algo_calls;
static uint32_t task_calls;

static efw_status_t hal_init(void *ctx)
{
    (void)ctx;
    ++hal_calls;
    return EFW_OK;
}

static efw_status_t hal_read(void *ctx, void *buf, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    ++hal_calls;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t hal_write(void *ctx, const void *buf, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    ++hal_calls;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t hal_ioctl(void *ctx, uint32_t cmd, void *arg)
{
    (void)ctx;
    (void)cmd;
    (void)arg;
    ++hal_calls;
    return EFW_OK;
}

static efw_status_t comm_open(void *ctx)
{
    (void)ctx;
    ++comm_calls;
    return EFW_OK;
}

static efw_status_t comm_close(void *ctx)
{
    (void)ctx;
    ++comm_calls;
    return EFW_OK;
}

static efw_status_t comm_send(void *ctx, const uint8_t *data, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    ++comm_calls;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t comm_recv(void *ctx, uint8_t *data, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    ++comm_calls;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t sensor_init(void *ctx)
{
    (void)ctx;
    ++sensor_calls;
    return EFW_OK;
}

static efw_status_t sensor_read(void *ctx, void *out, uint16_t out_size)
{
    (void)ctx;
    (void)out;
    (void)out_size;
    ++sensor_calls;
    return EFW_OK;
}

static efw_status_t actuator_init(void *ctx)
{
    (void)ctx;
    ++actuator_calls;
    return EFW_OK;
}

static efw_status_t actuator_enable(void *ctx)
{
    (void)ctx;
    ++actuator_calls;
    return EFW_OK;
}

static efw_status_t actuator_disable(void *ctx)
{
    (void)ctx;
    ++actuator_calls;
    return EFW_OK;
}

static efw_status_t actuator_write(void *ctx, const void *cmd, uint16_t cmd_size)
{
    (void)ctx;
    (void)cmd;
    (void)cmd_size;
    ++actuator_calls;
    return EFW_OK;
}

static efw_status_t algo_run(void *ctx, const void *in, uint16_t in_size,
                             void *out, uint16_t out_size)
{
    (void)ctx;
    (void)in;
    (void)in_size;
    (void)out;
    (void)out_size;
    ++algo_calls;
    return EFW_OK;
}

static efw_status_t task_run(void *ctx)
{
    (void)ctx;
    ++task_calls;
    return EFW_OK;
}

int main(void)
{
    static const efw_hal_ops_t hal = {
    .base = { "handle_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    0u,
    hal_init,
    hal_read,
    hal_write,
    hal_ioctl,
    0
};
    static const efw_hal_ops_t middle_hal = {
    .base = { "middle_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    1u,
    0,
    0,
    0,
    0,
    0
};
    static const efw_hal_ops_t last_hal = {
    .base = { "last_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    2u,
    0,
    0,
    0,
    0,
    0
};
    static const efw_comm_ops_t comm = {
    { "handle_comm", EFW_IO_KIND_COMM, 0 },
    EFW_COMM_UART,
    "handle_hal",
    comm_open,
    comm_close,
    comm_send,
    comm_recv
};
    static efw_sensor_ops_t sensor = {
        { .name = "handle_sensor", .kind = EFW_DEVICE_KIND_SENSOR, .init = sensor_init },
        EFW_SENSOR_CUSTOM, 1u, sensor_read
    };
    static efw_actuator_ops_t actuator = {
        { .name = "handle_actuator", .kind = EFW_DEVICE_KIND_ACTUATOR, .init = actuator_init },
        EFW_ACTUATOR_CUSTOM, actuator_enable, actuator_disable, actuator_write
    };
    static const efw_algo_ops_t algo = {
        { "handle_algo", EFW_COMPUTE_KIND_ALGORITHM, 0, 0, algo_run },
    EFW_ALGO_CUSTOM
    };
    static const efw_scheduler_task_descriptor_t task = {
        .name = "handle_task",
        .fn = task_run,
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
    static const efw_hal_ops_t empty_hal = {
    .base = { "", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    0u,
    0,
    0,
    0,
    0,
    0
};
    static const efw_comm_ops_t empty_comm = {
    { "", EFW_IO_KIND_COMM, 0 },
    EFW_COMM_UART,
    0,
    comm_open,
    comm_close,
    comm_send,
    comm_recv
};
    static const efw_sensor_ops_t empty_sensor = {
        { .name = "", .kind = EFW_DEVICE_KIND_SENSOR, .init = sensor_init },
        EFW_SENSOR_CUSTOM, 0u, sensor_read
    };
    static const efw_actuator_ops_t empty_actuator = {
        { .name = "", .kind = EFW_DEVICE_KIND_ACTUATOR, .init = actuator_init },
        EFW_ACTUATOR_CUSTOM, 0, 0, actuator_write
    };
    static const efw_algo_ops_t empty_algo = {
        { "", EFW_COMPUTE_KIND_ALGORITHM, 0, 0, algo_run },
    EFW_ALGO_CUSTOM
    };
    static const efw_module_ops_t empty_module = {
        "", EFW_MODULE_APP, 0u, 0, hal_init, hal_init, hal_init, hal_init, { 0 }, 0
    };
    static const efw_scheduler_task_descriptor_t empty_task = {
        .name = "",
        .fn = task_run,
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
    efw_hal_handle_t hal_handle;
    efw_hal_handle_t middle_handle;
    efw_hal_handle_t last_handle;
    efw_comm_handle_t comm_handle;
    efw_sensor_handle_t sensor_handle;
    efw_actuator_handle_t actuator_handle;
    efw_algo_handle_t algo_handle;
    efw_scheduler_handle_t task_handle;
    efw_hal_handle_t bound_hal_handle;
    efw_comm_handle_t bound_comm_handle;
    efw_hal_handle_t epoch_handle;
    efw_hal_handle_t stale_handle;
    efw_hal_handle_t replacement_handle;
    efw_scheduler_handle_t forbidden_task_handle;
    const efw_hal_ops_t *hal_out;
    const efw_comm_ops_t *comm_out;
    const efw_sensor_ops_t *sensor_out;
    const efw_actuator_ops_t *actuator_out;
    const efw_algo_ops_t *algo_out;
    const efw_scheduler_slot_t *task_out;
    uint8_t buffer[4] = { 0 };
    uint16_t actual = 0u;
    efw_actuator_cmd_t command = { 1.0f };
    uint32_t result = 0u;
    efw_handle_registry_t oversized_registry = { 0 };
    efw_handle_slot_t one_handle_slot = { 0 };
    efw_handle_registry_t raw_registry = { 0 };
    efw_handle_slot_t raw_slot[1];
    efw_handle_registry_t reinit_registry = { 0 };
    efw_handle_slot_t reinit_first_slot = { 0 };
    efw_handle_slot_t reinit_second_slot = { 0 };
    uint8_t raw_object;
    uint8_t reinit_first_object;
    uint8_t reinit_second_object;
    efw_handle_t reinit_handle;
    efw_handle_t reinit_replacement;
    uint32_t initial_epoch;

    CHECK(efw_handle_registry_init(&oversized_registry, &one_handle_slot,
                                   (size_t)EFW_HANDLE_INDEX_MASK + 1u,
                                   EFW_HANDLE_TAG_HAL) == EFW_ERR_RANGE);
    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_hal_register(&empty_hal) == EFW_ERR_INVALID);
    CHECK(efw_comm_register(&empty_comm) == EFW_ERR_INVALID);
    CHECK(efw_sensor_register(&empty_sensor) == EFW_ERR_INVALID);
    CHECK(efw_actuator_register(&empty_actuator) == EFW_ERR_INVALID);
    CHECK(efw_algo_register(&empty_algo) == EFW_ERR_INVALID);
    CHECK(efw_module_register(&empty_module) == EFW_ERR_INVALID);
    CHECK(efw_scheduler_register_descriptor(&empty_task) == EFW_ERR_RANGE);
    {
        static efw_sm_context_t empty_sm;
        CHECK(efw_sm_init(&empty_sm, "", 0, 0, 0u) == EFW_ERR_INVALID);
    }
    CHECK(efw_handle_registry_init(&raw_registry, raw_slot, 1u,
                                   EFW_HANDLE_TAG_HAL) == EFW_OK);
    for (uint32_t i = 0u; i < EFW_HANDLE_GENERATION_MASK - 1u; ++i) {
        CHECK(efw_handle_registry_attach(&raw_registry, &raw_object) == EFW_OK);
        CHECK(efw_handle_registry_detach(&raw_registry, &raw_object) == EFW_OK);
    }
    CHECK(efw_handle_registry_attach(&raw_registry, &raw_object) == EFW_OK);
    CHECK(efw_handle_registry_detach(&raw_registry, &raw_object) == EFW_OK);
    CHECK(efw_handle_registry_attach(&raw_registry, &raw_object) == EFW_ERR_FULL);
    CHECK(efw_handle_registry_init(&reinit_registry, &reinit_first_slot, 1u,
                                   EFW_HANDLE_TAG_HAL) == EFW_OK);
    CHECK(efw_handle_registry_attach(&reinit_registry, &reinit_first_object) == EFW_OK);
    CHECK(efw_handle_registry_get(&reinit_registry, &reinit_first_object,
                                  &reinit_handle) == EFW_OK);
    CHECK(efw_handle_registry_init(&reinit_registry, &reinit_second_slot, 1u,
                                   EFW_HANDLE_TAG_HAL) == EFW_OK);
    CHECK(efw_handle_registry_attach(&reinit_registry, &reinit_second_object) == EFW_OK);
    CHECK(efw_handle_registry_get(&reinit_registry, &reinit_second_object,
                                  &reinit_replacement) == EFW_OK);
    CHECK(reinit_replacement != reinit_handle);
    {
        const void *reinit_object = 0;
        CHECK(efw_handle_registry_resolve(&reinit_registry, reinit_handle,
                                          &reinit_object) == EFW_ERR_INVALID_HANDLE);
    }
    initial_epoch = efw_lifecycle_get_epoch();
    CHECK(initial_epoch != 0u);
    CHECK(efw_hal_register(&hal) == EFW_OK);
    CHECK(efw_hal_register(&middle_hal) == EFW_OK);
    CHECK(efw_hal_register(&last_hal) == EFW_OK);
    CHECK(efw_comm_register(&comm) == EFW_OK);
    CHECK(efw_hal_get_handle("handle_hal", &hal_handle) == EFW_OK);
    CHECK(efw_comm_get_handle("handle_comm", &comm_handle) == EFW_OK);
    sensor.base.io = efw_io_handle_from_hal(hal_handle);
    actuator.base.io = efw_io_handle_from_comm(comm_handle);
    CHECK(efw_sensor_register(&sensor) == EFW_OK);
    CHECK(efw_actuator_register(&actuator) == EFW_OK);
    CHECK(efw_algo_register(&algo) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&task) == EFW_OK);

    epoch_handle = hal_handle;
    CHECK(efw_hal_get_handle("middle_hal", &middle_handle) == EFW_OK);
    CHECK(efw_hal_get_handle("last_hal", &last_handle) == EFW_OK);
    CHECK(efw_sensor_get_handle("handle_sensor", &sensor_handle) == EFW_OK);
    CHECK(efw_actuator_get_handle("handle_actuator", &actuator_handle) == EFW_OK);
    CHECK(efw_algo_get_handle("handle_algo", &algo_handle) == EFW_OK);
    CHECK(efw_scheduler_get_handle("handle_task", &task_handle) == EFW_OK);
    CHECK(hal_handle != 0u && comm_handle != 0u && sensor_handle != 0u);

    CHECK(efw_hal_get_by_handle(hal_handle, &hal_out) == EFW_OK);
    CHECK(hal_out == &hal);
    CHECK(efw_comm_get_by_handle(comm_handle, &comm_out) == EFW_OK);
    CHECK(comm_out == &comm);
    CHECK(efw_sensor_get_by_handle(sensor_handle, &sensor_out) == EFW_OK);
    CHECK(sensor_out == &sensor);
    CHECK(efw_actuator_get_by_handle(actuator_handle, &actuator_out) == EFW_OK);
    CHECK(actuator_out == &actuator);
    CHECK(efw_algo_get_by_handle(algo_handle, &algo_out) == EFW_OK);
    CHECK(algo_out == &algo);
    CHECK(efw_scheduler_get_by_handle(task_handle, &task_out) == EFW_OK);
    CHECK(task_out->def.name == task.name);

    CHECK(efw_comm_bind_hal_handle(comm_handle, &bound_hal_handle) == EFW_OK);
    CHECK(bound_hal_handle == hal_handle);
    CHECK(efw_sensor_bind_hal_handle(sensor_handle, &bound_hal_handle) == EFW_OK);
    CHECK(bound_hal_handle == hal_handle);
    CHECK(efw_sensor_bind_comm_handle(sensor_handle, &bound_comm_handle) == EFW_ERR_NOT_FOUND);
    CHECK(efw_actuator_bind_hal_handle(actuator_handle, &bound_hal_handle) == EFW_ERR_NOT_FOUND);
    CHECK(efw_actuator_bind_comm_handle(actuator_handle, &bound_comm_handle) == EFW_OK);
    CHECK(bound_comm_handle == comm_handle);

    CHECK(efw_hal_get_by_handle(comm_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_hal_get_by_handle(0u, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_hal_init_device_handle(hal_handle) == EFW_OK);
    CHECK(efw_hal_read_handle(hal_handle, buffer, sizeof(buffer), &actual) == EFW_OK);
    CHECK(actual == sizeof(buffer));
    CHECK(efw_hal_write_handle(hal_handle, buffer, sizeof(buffer), &actual) == EFW_OK);
    CHECK(efw_hal_ioctl_handle(hal_handle, 1u, &result) == EFW_OK);
    CHECK(efw_comm_open_handle(comm_handle) == EFW_OK);
    CHECK(efw_comm_close_handle(comm_handle) == EFW_OK);
    CHECK(efw_comm_send_handle(comm_handle, buffer, sizeof(buffer), &actual) == EFW_OK);
    CHECK(efw_comm_recv_handle(comm_handle, buffer, sizeof(buffer), &actual) == EFW_OK);
    CHECK(efw_sensor_init_device_handle(sensor_handle) == EFW_OK);
    CHECK(efw_sensor_read_handle(sensor_handle, buffer, sizeof(buffer)) == EFW_OK);
    CHECK(efw_actuator_init_device_handle(actuator_handle) == EFW_OK);
    CHECK(efw_actuator_enable_handle(actuator_handle) == EFW_OK);
    CHECK(efw_actuator_disable_handle(actuator_handle) == EFW_OK);
    CHECK(efw_actuator_write_handle(actuator_handle, &command, sizeof(command)) == EFW_OK);
    CHECK(efw_algo_run_handle(algo_handle, &result, sizeof(result), &result, sizeof(result)) == EFW_OK);

    CHECK(efw_hal_get_handle("middle_hal", &stale_handle) == EFW_OK);
    CHECK(efw_hal_unregister("middle_hal") == EFW_OK);
    CHECK(efw_hal_get_by_handle(stale_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_hal_get_by_handle(last_handle, &hal_out) == EFW_OK);
    CHECK(hal_out == &last_hal);
    CHECK(efw_hal_register(&middle_hal) == EFW_OK);
    CHECK(efw_hal_get_handle("middle_hal", &replacement_handle) == EFW_OK);
    CHECK(replacement_handle != stale_handle);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_hal_get_handle("handle_hal", &replacement_handle) == EFW_ERR_FROZEN);
    CHECK(efw_scheduler_get_handle("handle_task", &forbidden_task_handle) == EFW_ERR_FROZEN);
    CHECK(efw_hal_read_handle(hal_handle, buffer, sizeof(buffer), &actual) == EFW_OK);
    CHECK(efw_comm_send_handle(comm_handle, buffer, sizeof(buffer), &actual) == EFW_OK);
    CHECK(efw_sensor_read_handle(sensor_handle, buffer, sizeof(buffer)) == EFW_OK);
    CHECK(efw_actuator_write_handle(actuator_handle, &command, sizeof(command)) == EFW_OK);
    CHECK(efw_algo_run_handle(algo_handle, &result, sizeof(result), &result, sizeof(result)) == EFW_OK);
    CHECK(efw_scheduler_pause_handle(task_handle) == EFW_OK);
    CHECK(efw_scheduler_get_by_handle(task_handle, &task_out) == EFW_OK);
    CHECK(task_out->active == 0u);
    CHECK(efw_scheduler_resume_handle(task_handle) == EFW_OK);
    CHECK(efw_scheduler_resume_handle(task_handle) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_actuator_write_handle(actuator_handle, &command, sizeof(command)) == EFW_ERR_INVALID_STATE);
    CHECK(efw_actuator_enable_handle(actuator_handle) == EFW_ERR_INVALID_STATE);
    CHECK(efw_actuator_disable_handle(actuator_handle) == EFW_OK);

    CHECK(efw_lifecycle_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_CONFIGURING) == EFW_OK);
    CHECK(efw_hal_get_by_handle(hal_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_lifecycle_get_epoch() != initial_epoch);
    CHECK(efw_hal_get_by_handle(hal_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_hal_register(&hal) == EFW_OK);
    CHECK(efw_hal_get_handle("handle_hal", &replacement_handle) == EFW_OK);
    CHECK(replacement_handle != epoch_handle);
    CHECK(efw_hal_get_by_handle(epoch_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(hal_calls > 0u && comm_calls > 0u && sensor_calls > 0u);
    CHECK(actuator_calls > 0u && algo_calls > 0u);
    return 0;
}
