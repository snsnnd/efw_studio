#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "efw/compute.h"
#include "internal/scheduler.h"
#include "efw/devices.h"
#include "efw/io.h"
#include "efw/logic.h"
#include "efw/platform/host.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static efw_status_t hal_read(void *ctx, void *buf, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t hal_write(void *ctx, const void *buf,
                              uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t hal_ioctl(void *ctx, uint32_t cmd, void *arg)
{
    (void)ctx;
    (void)cmd;
    (void)arg;
    return EFW_OK;
}

static efw_status_t comm_send(void *ctx, const uint8_t *data,
                              uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t comm_recv(void *ctx, uint8_t *data,
                              uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t sensor_read(void *ctx, void *out, uint16_t out_size)
{
    (void)ctx;
    (void)out;
    (void)out_size;
    return EFW_OK;
}

static efw_status_t actuator_write(void *ctx, const void *cmd, uint16_t cmd_size)
{
    (void)ctx;
    (void)cmd;
    (void)cmd_size;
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

static efw_status_t task_run(void *ctx)
{
    (void)ctx;
    return EFW_OK;
}

static efw_status_t state_enter_fails(void *ctx)
{
    (void)ctx;
    return EFW_ERR_IO;
}

static const efw_hal_ops_t registry_hal = {
    "registry_hal", EFW_HAL_GPIO, 0u, 0, 0, hal_read, hal_write, hal_ioctl, 0
};

static const efw_hal_ops_t registry_hal_second = {
    "registry_hal_second", EFW_HAL_GPIO, 1u, 0, 0, hal_read, hal_write, hal_ioctl, 0
};

static const efw_comm_ops_t registry_comm = {
    "registry_comm", EFW_COMM_UART, "registry_hal", 0, 0, 0, comm_send, comm_recv
};

static const efw_sensor_ops_t registry_sensor = {
    "registry_sensor", EFW_SENSOR_CUSTOM, 1u,
    "registry_hal", "registry_comm", 0, 0, sensor_read
};

static const efw_actuator_ops_t registry_actuator = {
    "registry_actuator", EFW_ACTUATOR_CUSTOM,
    "registry_hal", "registry_comm", 0, 0, 0, 0, actuator_write
};

static const efw_algo_ops_t registry_algorithm = {
    "registry_algorithm", EFW_ALGO_CUSTOM, 0, algorithm_run
};

static const efw_module_ops_t registry_module = {
    .name = "registry_module",
    .type = EFW_MODULE_SERVICE,
    .priority = 0u,
    .ctx = 0,
    .init = 0,
    .start = 0,
    .stop = 0,
    .poll = 0,
#if EFW_ENABLE_SCHEDULER
    .config = { 0 },
#endif
    .fault = 0
};

static const efw_module_ops_t registry_module_second = {
    .name = "registry_module_second",
    .type = EFW_MODULE_APP,
    .priority = 1u,
    .ctx = 0,
    .init = 0,
    .start = 0,
    .stop = 0,
    .poll = 0,
#if EFW_ENABLE_SCHEDULER
    .config = { 0 },
#endif
    .fault = 0
};

static const efw_scheduler_task_def_t registry_task = {
    "registry_task", 10u, task_run, 0, 0u, 0u,
    EFW_MODULE_CRITICALITY_BEST_EFFORT,
    EFW_MODULE_OVERRUN_RECORD,
    EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
};

static const efw_state_def_t registry_state = {
    "registry_state", 0, 0, 0, 0
};

static const efw_state_def_t failing_state = {
    "failing_state", 0, state_enter_fails, 0, 0
};

static uint32_t enumerate_attempts;
static efw_status_t enumerate_status;

static void enumerate_hal(const efw_hal_ops_t *ops, void *user)
{
    (void)user;
    ++enumerate_attempts;
    enumerate_status = efw_hal_unregister(ops->name);
}

static void enumerate_comm(const efw_comm_ops_t *ops, void *user)
{
    (void)user;
    ++enumerate_attempts;
    enumerate_status = efw_comm_unregister(ops->name);
}

static void enumerate_sensor(const efw_sensor_ops_t *ops, void *user)
{
    (void)user;
    ++enumerate_attempts;
    enumerate_status = efw_sensor_unregister(ops->name);
}

static void enumerate_actuator(const efw_actuator_ops_t *ops, void *user)
{
    (void)user;
    ++enumerate_attempts;
    enumerate_status = efw_actuator_unregister(ops->name);
}

static void enumerate_algorithm(const efw_algo_ops_t *ops, void *user)
{
    (void)user;
    ++enumerate_attempts;
    enumerate_status = efw_algo_unregister(ops->name);
}

static void enumerate_module(const efw_module_ops_t *ops, void *user)
{
    (void)user;
    ++enumerate_attempts;
    enumerate_status = efw_module_unregister(ops->name);
}

static void enumerate_sm(efw_sm_context_t *ctx, void *user)
{
    (void)user;
    ++enumerate_attempts;
    enumerate_status = efw_sm_unregister(ctx->name);
}

static int init_host_framework(void)
{
    if (efw_init() != EFW_OK) return 0;
    return efw_platform_host_init() == EFW_OK;
}

static int test_pool_lifecycle_contract(void)
{
    static const efw_hal_ops_t *hal_pool[1];
    static const efw_comm_ops_t *comm_pool[1];
    static const efw_sensor_ops_t *sensor_pool[1];
    static const efw_actuator_ops_t *actuator_pool[1];
    static const efw_algo_ops_t *algorithm_pool[1];
    static const efw_module_ops_t *module_pool[1];
    efw_hal_handle_t hal_handle;
    efw_hal_handle_t replacement_hal_handle;
    efw_comm_handle_t comm_handle;
    efw_sensor_handle_t sensor_handle;
    efw_actuator_handle_t actuator_handle;
    efw_algo_handle_t algorithm_handle;
    efw_module_handle_t module_handle;
    const efw_hal_ops_t *hal_out;
    const efw_comm_ops_t *comm_out;
    const efw_sensor_ops_t *sensor_out;
    const efw_actuator_ops_t *actuator_out;
    const efw_algo_ops_t *algorithm_out;
    const efw_module_ops_t *module_out;

    CHECK(init_host_framework());

    CHECK(efw_hal_register(&registry_hal) == EFW_OK);
    CHECK(efw_hal_get_handle(registry_hal.name, &hal_handle) == EFW_OK);
    CHECK(efw_hal_registry_init_pool(0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_hal_registry_init_pool(hal_pool, EFW_MAX_HALS + 1u) == EFW_ERR_RANGE);
    CHECK(efw_hal_registry_init_pool(hal_pool, 1u) == EFW_ERR_BUSY);
    CHECK(efw_hal_count() == 1u);
    CHECK(efw_hal_get_by_handle(hal_handle, &hal_out) == EFW_OK);
    CHECK(hal_out == &registry_hal);
    CHECK(efw_hal_unregister(registry_hal.name) == EFW_OK);
    CHECK(efw_hal_registry_init_pool(hal_pool, 1u) == EFW_OK);
    CHECK(efw_hal_register(&registry_hal) == EFW_OK);
    CHECK(efw_hal_register(&registry_hal_second) == EFW_ERR_FULL);
    CHECK(hal_pool[0] == &registry_hal);
    CHECK(efw_hal_get_handle(registry_hal.name, &replacement_hal_handle) == EFW_OK);
    CHECK(replacement_hal_handle != hal_handle);
    CHECK(efw_hal_get_by_handle(hal_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_hal_unregister(registry_hal.name) == EFW_OK);
    CHECK(efw_hal_registry_init() == EFW_OK);

    CHECK(efw_hal_register(&registry_hal) == EFW_OK);
    CHECK(efw_comm_registry_init_pool(comm_pool, 1u) == EFW_OK);
    CHECK(efw_comm_register(&registry_comm) == EFW_OK);
    CHECK(comm_pool[0] == &registry_comm);
    CHECK(efw_comm_get_handle(registry_comm.name, &comm_handle) == EFW_OK);
    CHECK(efw_comm_registry_init_pool(0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_comm_registry_init_pool(comm_pool, EFW_MAX_COMMS + 1u) == EFW_ERR_RANGE);
    CHECK(efw_comm_registry_init_pool(comm_pool, 1u) == EFW_ERR_BUSY);
    CHECK(efw_comm_count_by_type(EFW_COMM_UART) == 1u);
    CHECK(efw_comm_get_by_handle(comm_handle, &comm_out) == EFW_OK);
    CHECK(comm_out == &registry_comm);
    CHECK(efw_comm_unregister(registry_comm.name) == EFW_OK);
    CHECK(efw_comm_registry_init() == EFW_OK);
    CHECK(efw_hal_unregister(registry_hal.name) == EFW_OK);

    CHECK(efw_hal_register(&registry_hal) == EFW_OK);
    CHECK(efw_comm_register(&registry_comm) == EFW_OK);
    CHECK(efw_sensor_registry_init_pool(sensor_pool, 1u) == EFW_OK);
    CHECK(efw_sensor_register(&registry_sensor) == EFW_OK);
    CHECK(sensor_pool[0] == &registry_sensor);
    CHECK(efw_sensor_get_handle(registry_sensor.name, &sensor_handle) == EFW_OK);
    CHECK(efw_sensor_registry_init_pool(0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_sensor_registry_init_pool(sensor_pool, EFW_MAX_SENSORS + 1u) == EFW_ERR_RANGE);
    CHECK(efw_sensor_registry_init_pool(sensor_pool, 1u) == EFW_ERR_BUSY);
    CHECK(efw_sensor_count() == 1u);
    CHECK(efw_sensor_get_by_handle(sensor_handle, &sensor_out) == EFW_OK);
    CHECK(sensor_out == &registry_sensor);
    CHECK(efw_sensor_unregister(registry_sensor.name) == EFW_OK);
    CHECK(efw_sensor_registry_init() == EFW_OK);

    CHECK(efw_actuator_registry_init_pool(actuator_pool, 1u) == EFW_OK);
    CHECK(efw_actuator_register(&registry_actuator) == EFW_OK);
    CHECK(actuator_pool[0] == &registry_actuator);
    CHECK(efw_actuator_get_handle(registry_actuator.name, &actuator_handle) == EFW_OK);
    CHECK(efw_actuator_registry_init_pool(0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_actuator_registry_init_pool(actuator_pool,
                                          EFW_MAX_ACTUATORS + 1u) == EFW_ERR_RANGE);
    CHECK(efw_actuator_registry_init_pool(actuator_pool, 1u) == EFW_ERR_BUSY);
    CHECK(efw_actuator_count() == 1u);
    CHECK(efw_actuator_get_by_handle(actuator_handle, &actuator_out) == EFW_OK);
    CHECK(actuator_out == &registry_actuator);
    CHECK(efw_actuator_unregister(registry_actuator.name) == EFW_OK);
    CHECK(efw_actuator_registry_init() == EFW_OK);
    CHECK(efw_comm_unregister(registry_comm.name) == EFW_OK);
    CHECK(efw_hal_unregister(registry_hal.name) == EFW_OK);

    CHECK(efw_algo_registry_init_pool(algorithm_pool, 1u) == EFW_OK);
    CHECK(efw_algo_register(&registry_algorithm) == EFW_OK);
    CHECK(algorithm_pool[0] == &registry_algorithm);
    CHECK(efw_algo_get_handle(registry_algorithm.name, &algorithm_handle) == EFW_OK);
    CHECK(efw_algo_registry_init_pool(0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_algo_registry_init_pool(algorithm_pool, EFW_MAX_ALGOS + 1u) == EFW_ERR_RANGE);
    CHECK(efw_algo_registry_init_pool(algorithm_pool, 1u) == EFW_ERR_BUSY);
    CHECK(efw_algo_count() == 1u);
    CHECK(efw_algo_get_by_handle(algorithm_handle, &algorithm_out) == EFW_OK);
    CHECK(algorithm_out == &registry_algorithm);
    CHECK(efw_algo_unregister(registry_algorithm.name) == EFW_OK);
    CHECK(efw_algo_registry_init() == EFW_OK);

    CHECK(efw_module_registry_init_pool(module_pool, 1u) == EFW_OK);
    CHECK(efw_module_register(&registry_module) == EFW_OK);
    CHECK(efw_module_register(&registry_module_second) == EFW_ERR_FULL);
    CHECK(module_pool[0] == &registry_module);
    CHECK(efw_module_get_handle(registry_module.name, &module_handle) == EFW_OK);
    CHECK(efw_module_registry_init_pool(0, 1u) == EFW_ERR_INVALID);
    CHECK(efw_module_registry_init_pool(module_pool, EFW_MAX_MODULES + 1u) == EFW_ERR_RANGE);
    CHECK(efw_module_registry_init_pool(module_pool, 1u) == EFW_ERR_BUSY);
    CHECK(efw_module_count() == 1u);
    CHECK(efw_module_get_by_handle(module_handle, &module_out) == EFW_OK);
    CHECK(module_out == &registry_module);
    CHECK(efw_module_unregister(registry_module.name) == EFW_OK);
    CHECK(efw_module_registry_init() == EFW_OK);

    CHECK(efw_sm_registry_init() == EFW_OK);
    {
        static efw_sm_context_t state_machine;
        efw_sm_handle_t state_machine_handle;
        efw_sm_context_t *state_machine_out;
        CHECK(efw_sm_init(&state_machine, "registry_sm", &registry_state, 0, 0u) == EFW_OK);
        CHECK(efw_sm_register(&state_machine) == EFW_OK);
        CHECK(efw_sm_get_handle(state_machine.name, &state_machine_handle) == EFW_OK);
        CHECK(efw_sm_registry_init() == EFW_ERR_BUSY);
        CHECK(efw_sm_get_by_handle(state_machine_handle, &state_machine_out) == EFW_OK);
        CHECK(state_machine_out == &state_machine);
        CHECK(efw_sm_unregister(state_machine.name) == EFW_OK);
    }
    CHECK(efw_sm_registry_init() == EFW_OK);
    return 0;
}

static int test_dependency_registration_rollback(void)
{
    const efw_comm_ops_t *comm_out;
    const efw_sensor_ops_t *sensor_out;
    const efw_actuator_ops_t *actuator_out;

    CHECK(init_host_framework());
    CHECK(efw_hal_register(&registry_hal) == EFW_OK);

    CHECK(efw_dependency_add(EFW_DEPENDENCY_COMM, registry_comm.name,
                             EFW_DEPENDENCY_HAL, registry_hal.name) == EFW_OK);
    CHECK(efw_comm_register(&registry_comm) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_comm_get(registry_comm.name, &comm_out) == EFW_ERR_NOT_FOUND);
    CHECK(efw_comm_count_by_type(EFW_COMM_UART) == 0u);
    CHECK(efw_dependency_has_edge(EFW_DEPENDENCY_COMM, registry_comm.name,
                                  EFW_DEPENDENCY_HAL, registry_hal.name));
    CHECK(efw_dependency_remove(EFW_DEPENDENCY_COMM, registry_comm.name,
                                EFW_DEPENDENCY_HAL, registry_hal.name) == EFW_OK);
    CHECK(efw_comm_register(&registry_comm) == EFW_OK);

    CHECK(efw_dependency_add(EFW_DEPENDENCY_SENSOR, registry_sensor.name,
                             EFW_DEPENDENCY_COMM, registry_comm.name) == EFW_OK);
    CHECK(efw_sensor_register(&registry_sensor) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_sensor_count() == 0u);
    CHECK(efw_sensor_get(registry_sensor.name, &sensor_out) == EFW_ERR_NOT_FOUND);
    CHECK(!efw_dependency_has_edge(EFW_DEPENDENCY_SENSOR, registry_sensor.name,
                                   EFW_DEPENDENCY_HAL, registry_hal.name));
    CHECK(efw_dependency_has_edge(EFW_DEPENDENCY_SENSOR, registry_sensor.name,
                                  EFW_DEPENDENCY_COMM, registry_comm.name));
    CHECK(efw_dependency_remove(EFW_DEPENDENCY_SENSOR, registry_sensor.name,
                                EFW_DEPENDENCY_COMM, registry_comm.name) == EFW_OK);
    CHECK(efw_sensor_register(&registry_sensor) == EFW_OK);

    CHECK(efw_dependency_add(EFW_DEPENDENCY_ACTUATOR, registry_actuator.name,
                             EFW_DEPENDENCY_COMM, registry_comm.name) == EFW_OK);
    CHECK(efw_actuator_register(&registry_actuator) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_actuator_count() == 0u);
    CHECK(efw_actuator_get(registry_actuator.name, &actuator_out) == EFW_ERR_NOT_FOUND);
    CHECK(!efw_dependency_has_edge(EFW_DEPENDENCY_ACTUATOR, registry_actuator.name,
                                   EFW_DEPENDENCY_HAL, registry_hal.name));
    CHECK(efw_dependency_has_edge(EFW_DEPENDENCY_ACTUATOR, registry_actuator.name,
                                  EFW_DEPENDENCY_COMM, registry_comm.name));
    CHECK(efw_dependency_remove(EFW_DEPENDENCY_ACTUATOR, registry_actuator.name,
                                EFW_DEPENDENCY_COMM, registry_comm.name) == EFW_OK);
    CHECK(efw_actuator_register(&registry_actuator) == EFW_OK);

    CHECK(efw_sensor_unregister(registry_sensor.name) == EFW_OK);
    CHECK(efw_actuator_unregister(registry_actuator.name) == EFW_OK);
    CHECK(efw_comm_unregister(registry_comm.name) == EFW_OK);
    CHECK(efw_hal_unregister(registry_hal.name) == EFW_OK);
    CHECK(efw_dependency_count() == 0u);
    return 0;
}

static int test_enumeration_contract(void)
{
    static efw_sm_context_t state_machine;
    efw_sm_context_t *state_machine_out;

    CHECK(init_host_framework());
    CHECK(efw_hal_register(&registry_hal) == EFW_OK);
    CHECK(efw_comm_register(&registry_comm) == EFW_OK);
    {
        static const efw_sensor_ops_t enumeration_sensor = {
            "enumeration_sensor", EFW_SENSOR_CUSTOM, 1u, 0, 0, 0, 0, sensor_read
        };
        static const efw_actuator_ops_t enumeration_actuator = {
            "enumeration_actuator", EFW_ACTUATOR_CUSTOM, 0, 0, 0, 0, 0, 0, actuator_write
        };
        CHECK(efw_sensor_register(&enumeration_sensor) == EFW_OK);
        CHECK(efw_actuator_register(&enumeration_actuator) == EFW_OK);
    }
    CHECK(efw_algo_register(&registry_algorithm) == EFW_OK);
    CHECK(efw_module_register(&registry_module) == EFW_OK);
    CHECK(efw_sm_init(&state_machine, "enumeration_sm", &registry_state, 0, 0u) == EFW_OK);
    CHECK(efw_sm_register(&state_machine) == EFW_OK);

    enumerate_attempts = 0u;
    enumerate_status = EFW_OK;
    efw_hal_enumerate(enumerate_hal, 0);
    CHECK(enumerate_attempts == 1u && enumerate_status == EFW_ERR_BUSY);
    CHECK(efw_hal_count() == 1u);

    enumerate_attempts = 0u;
    efw_comm_enumerate(enumerate_comm, 0);
    CHECK(enumerate_attempts == 1u && enumerate_status == EFW_ERR_BUSY);
    CHECK(efw_comm_count_by_type(EFW_COMM_UART) == 1u);

    enumerate_attempts = 0u;
    efw_sensor_enumerate(enumerate_sensor, 0);
    CHECK(enumerate_attempts == 1u && enumerate_status == EFW_ERR_BUSY);
    CHECK(efw_sensor_count() == 1u);

    enumerate_attempts = 0u;
    efw_actuator_enumerate(enumerate_actuator, 0);
    CHECK(enumerate_attempts == 1u && enumerate_status == EFW_ERR_BUSY);
    CHECK(efw_actuator_count() == 1u);

    enumerate_attempts = 0u;
    efw_algo_enumerate(enumerate_algorithm, 0);
    CHECK(enumerate_attempts == 1u && enumerate_status == EFW_ERR_BUSY);
    CHECK(efw_algo_count() == 1u);

    enumerate_attempts = 0u;
    efw_module_enumerate(enumerate_module, 0);
    CHECK(enumerate_attempts == 1u && enumerate_status == EFW_ERR_BUSY);
    CHECK(efw_module_count() == 1u);

    enumerate_attempts = 0u;
    efw_sm_enumerate(enumerate_sm, 0);
    CHECK(enumerate_attempts == 1u && enumerate_status == EFW_ERR_BUSY);
    CHECK(efw_sm_count() == 1u);
    CHECK(efw_sm_get(state_machine.name, &state_machine_out) == EFW_OK);
    CHECK(state_machine_out == &state_machine);

    CHECK(efw_sm_unregister(state_machine.name) == EFW_OK);
    CHECK(efw_module_unregister(registry_module.name) == EFW_OK);
    CHECK(efw_algo_unregister(registry_algorithm.name) == EFW_OK);
    CHECK(efw_actuator_unregister("enumeration_actuator") == EFW_OK);
    CHECK(efw_sensor_unregister("enumeration_sensor") == EFW_OK);
    CHECK(efw_comm_unregister(registry_comm.name) == EFW_OK);
    CHECK(efw_hal_unregister(registry_hal.name) == EFW_OK);
    return 0;
}

static int test_epoch_and_state_machine_rollback(void)
{
    static efw_sm_context_t failed_state_machines[EFW_MAX_STATE_MACHINES];
    static efw_sm_context_t valid_state_machine;
    efw_hal_handle_t hal_handle;
    efw_comm_handle_t comm_handle;
    efw_sensor_handle_t sensor_handle;
    efw_actuator_handle_t actuator_handle;
    efw_algo_handle_t algorithm_handle;
    efw_module_handle_t module_handle;
    efw_scheduler_handle_t scheduler_handle;
    efw_sm_handle_t state_machine_handle;
    const efw_hal_ops_t *hal_out;
    const efw_comm_ops_t *comm_out;
    const efw_sensor_ops_t *sensor_out;
    const efw_actuator_ops_t *actuator_out;
    const efw_algo_ops_t *algorithm_out;
    const efw_module_ops_t *module_out;
    const efw_scheduler_slot_t *scheduler_out;
    efw_sm_context_t *state_machine_out;

    CHECK(init_host_framework());
    CHECK(efw_hal_register(&registry_hal) == EFW_OK);
    {
        static const efw_comm_ops_t epoch_comm = {
            "epoch_comm", EFW_COMM_UART, 0, 0, 0, 0, comm_send, comm_recv
        };
        static const efw_sensor_ops_t epoch_sensor = {
            "epoch_sensor", EFW_SENSOR_CUSTOM, 1u, 0, 0, 0, 0, sensor_read
        };
        static const efw_actuator_ops_t epoch_actuator = {
            "epoch_actuator", EFW_ACTUATOR_CUSTOM, 0, 0, 0, 0, 0, 0, actuator_write
        };
        CHECK(efw_comm_register(&epoch_comm) == EFW_OK);
        CHECK(efw_sensor_register(&epoch_sensor) == EFW_OK);
        CHECK(efw_actuator_register(&epoch_actuator) == EFW_OK);
        CHECK(efw_comm_get_handle(epoch_comm.name, &comm_handle) == EFW_OK);
        CHECK(efw_sensor_get_handle(epoch_sensor.name, &sensor_handle) == EFW_OK);
        CHECK(efw_actuator_get_handle(epoch_actuator.name, &actuator_handle) == EFW_OK);
    }
    CHECK(efw_hal_get_handle(registry_hal.name, &hal_handle) == EFW_OK);
    CHECK(efw_algo_register(&registry_algorithm) == EFW_OK);
    CHECK(efw_algo_get_handle(registry_algorithm.name, &algorithm_handle) == EFW_OK);
    CHECK(efw_module_register(&registry_module) == EFW_OK);
    CHECK(efw_module_get_handle(registry_module.name, &module_handle) == EFW_OK);
    CHECK(efw_scheduler_register(&registry_task) == EFW_OK);
    CHECK(efw_scheduler_get_handle(registry_task.name, &scheduler_handle) == EFW_OK);
    CHECK(efw_sm_init(&valid_state_machine, "epoch_sm", &registry_state, 0, 0u) == EFW_OK);
    CHECK(efw_sm_register(&valid_state_machine) == EFW_OK);
    CHECK(efw_sm_get_handle(valid_state_machine.name, &state_machine_handle) == EFW_OK);

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_hal_get_by_handle(hal_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_comm_get_by_handle(comm_handle, &comm_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_sensor_get_by_handle(sensor_handle, &sensor_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_actuator_get_by_handle(actuator_handle, &actuator_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_algo_get_by_handle(algorithm_handle, &algorithm_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_module_get_by_handle(module_handle, &module_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_scheduler_get_by_handle(scheduler_handle, &scheduler_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_sm_get_by_handle(state_machine_handle, &state_machine_out) == EFW_ERR_INVALID_HANDLE);

    for (size_t i = 0u; i < EFW_MAX_STATE_MACHINES; ++i) {
        CHECK(efw_sm_init(&failed_state_machines[i], "failed_sm",
                          &failing_state, 0, 0u) == EFW_ERR_IO);
        CHECK(failed_state_machines[i].name == 0);
        CHECK(failed_state_machines[i].current == 0);
        CHECK(failed_state_machines[i].transitions == 0);
        CHECK(failed_state_machines[i].transition_count == 0u);
        CHECK(failed_state_machines[i].elapsed_ms == 0u);
        CHECK(failed_state_machines[i].entered_ms == 0u);
    }
    CHECK(efw_sm_init(&valid_state_machine, "valid_sm", &registry_state, 0, 0u) == EFW_OK);
    CHECK(efw_sm_register(&valid_state_machine) == EFW_OK);
    CHECK(efw_sm_unregister(valid_state_machine.name) == EFW_OK);
    return 0;
}

int main(void)
{
    if (test_pool_lifecycle_contract() != 0) return 1;
    if (test_dependency_registration_rollback() != 0) return 1;
    if (test_enumeration_contract() != 0) return 1;
    return test_epoch_and_state_machine_rollback();
}
