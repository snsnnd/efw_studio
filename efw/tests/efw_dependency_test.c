#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/io_internal.h"
#include "internal/device_internal.h"
#include "internal/compute_internal.h"
#include "efw/compute.h"
#include "efw/devices.h"
#include "efw/io.h"
#include "efw/logic.h"

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t module_order_log[4];
static size_t module_order_n;
static const uint32_t provider_id = 1u;
static const uint32_t consumer_id = 2u;

static efw_status_t record_module_order(void *ctx)
{
    if (module_order_n >= sizeof(module_order_log) / sizeof(module_order_log[0])) {
        return EFW_ERR_RANGE;
    }
    module_order_log[module_order_n++] = *(const uint32_t *)ctx;
    return EFW_OK;
}

static const efw_module_ops_t dependency_provider_module = {
    .name = "dependency_provider_module",
    .type = EFW_MODULE_SERVICE,
    .priority = 20u,
    .ctx = (void *)&provider_id,
    .init = record_module_order,
    .start = record_module_order,
    .stop = record_module_order,
    .poll = record_module_order,
#if EFW_ENABLE_SCHEDULER
    .config = { 0 }
#endif
};

static const efw_module_ops_t dependency_consumer_module = {
    .name = "dependency_consumer_module",
    .type = EFW_MODULE_APP,
    .priority = 0u,
    .ctx = (void *)&consumer_id,
    .init = record_module_order,
    .start = record_module_order,
    .stop = record_module_order,
    .poll = record_module_order,
#if EFW_ENABLE_SCHEDULER
    .config = { 0 }
#endif
};

static efw_status_t send_data(void *ctx, const uint8_t *data,
                               uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

static efw_status_t recv_data(void *ctx, uint8_t *data,
                              uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

static efw_status_t read_sensor(void *ctx, void *out, uint16_t out_size)
{
    (void)ctx;
    (void)out;
    (void)out_size;
    return EFW_OK;
}

static efw_status_t write_actuator(void *ctx, const void *cmd, uint16_t cmd_size)
{
    (void)ctx;
    (void)cmd;
    (void)cmd_size;
    return EFW_OK;
}

static efw_status_t run_algorithm(void *ctx, const void *in, uint16_t in_size,
                                  void *out, uint16_t out_size)
{
    (void)ctx;
    (void)in;
    (void)in_size;
    (void)out;
    (void)out_size;
    return EFW_OK;
}

int main(void)
{
    static const efw_hal_ops_t hal = {
        .base = { "dependency_hal", EFW_IO_KIND_HAL, 0 },
        EFW_HAL_GPIO,
    0u,
    0,
    0,
    0,
    0,
    0
};
    static const efw_comm_ops_t comm = {
    { "dependency_comm", EFW_IO_KIND_COMM, 0 },
    EFW_COMM_UART,
    "dependency_hal",
    0,
    0,
    send_data,
    recv_data
};
    static efw_sensor_ops_t sensor = {
        { .name = "dependency_sensor", .kind = EFW_DEVICE_KIND_SENSOR },
        EFW_SENSOR_CUSTOM, 1u, read_sensor
    };
    static efw_actuator_ops_t actuator = {
        { .name = "dependency_actuator", .kind = EFW_DEVICE_KIND_ACTUATOR },
        EFW_ACTUATOR_CUSTOM, 0, 0, write_actuator
    };
    static const efw_algo_ops_t algorithm = {
        { "dependency_algorithm", EFW_COMPUTE_KIND_ALGORITHM, 0, 0, run_algorithm },
    EFW_ALGO_CUSTOM
    };
    efw_hal_handle_t hal_handle;
    efw_comm_handle_t comm_handle;
    const efw_hal_ops_t *hal_out;
    const efw_comm_ops_t *comm_out;

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_dependency_count() == 0u);
    CHECK(efw_dependency_init() == EFW_ERR_BUSY);
    CHECK(efw_dependency_add((efw_dependency_kind_t)0xFFu, "bad",
                             EFW_DEPENDENCY_CUSTOM, "resource") == EFW_ERR_INVALID);
    CHECK(efw_dependency_add(EFW_DEPENDENCY_CUSTOM, "graph_consumer",
                             EFW_DEPENDENCY_CUSTOM, "graph_resource") == EFW_OK);
    CHECK(efw_dependency_count() == 1u);
    CHECK(efw_dependency_has_dependents(EFW_DEPENDENCY_CUSTOM, "graph_resource"));
    CHECK(efw_dependency_add(EFW_DEPENDENCY_CUSTOM, "graph_consumer",
                             EFW_DEPENDENCY_CUSTOM, "graph_resource") == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_dependency_remove(EFW_DEPENDENCY_CUSTOM, "graph_consumer",
                                EFW_DEPENDENCY_CUSTOM, "graph_resource") == EFW_OK);
    CHECK(!efw_dependency_has_dependents(EFW_DEPENDENCY_CUSTOM, "graph_resource"));
    CHECK(efw_dependency_add(EFW_DEPENDENCY_CUSTOM, "cycle_a",
                             EFW_DEPENDENCY_CUSTOM, "cycle_b") == EFW_OK);
    CHECK(efw_dependency_add(EFW_DEPENDENCY_CUSTOM, "cycle_b",
                             EFW_DEPENDENCY_CUSTOM, "cycle_c") == EFW_OK);
    CHECK(efw_dependency_add(EFW_DEPENDENCY_CUSTOM, "cycle_c",
                             EFW_DEPENDENCY_CUSTOM, "cycle_a") == EFW_ERR_INVALID);
    CHECK(efw_dependency_count() == 2u);
    CHECK(efw_algo_register(&algorithm) == EFW_OK);
    CHECK(efw_dependency_add(EFW_DEPENDENCY_CUSTOM, "algorithm_user",
                             EFW_DEPENDENCY_ALGORITHM, algorithm.base.name) == EFW_OK);
    CHECK(efw_algo_unregister(algorithm.base.name) == EFW_ERR_BUSY);
    CHECK(efw_dependency_remove(EFW_DEPENDENCY_CUSTOM, "algorithm_user",
                                EFW_DEPENDENCY_ALGORITHM, algorithm.base.name) == EFW_OK);
    CHECK(efw_algo_unregister(algorithm.base.name) == EFW_OK);
    CHECK(efw_hal_register(&hal) == EFW_OK);
    CHECK(efw_comm_register(&comm) == EFW_OK);
    CHECK(efw_hal_get_handle(hal.base.name, &hal_handle) == EFW_OK);
    CHECK(efw_comm_get_handle(comm.base.name, &comm_handle) == EFW_OK);
    sensor.base.io = efw_io_handle_from_comm(comm_handle);
    actuator.base.io = efw_io_handle_from_comm(comm_handle);
    CHECK(efw_sensor_register(&sensor) == EFW_OK);
    CHECK(efw_actuator_register(&actuator) == EFW_OK);

    CHECK(efw_comm_unregister(comm.base.name) == EFW_ERR_BUSY);
    CHECK(efw_hal_unregister(hal.base.name) == EFW_ERR_BUSY);
    CHECK(efw_sensor_unregister(sensor.base.name) == EFW_OK);
    CHECK(efw_actuator_unregister(actuator.base.name) == EFW_OK);
    CHECK(efw_comm_unregister(comm.base.name) == EFW_OK);
    CHECK(efw_hal_unregister(hal.base.name) == EFW_OK);
    CHECK(efw_comm_get_by_handle(comm_handle, &comm_out) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_hal_get_by_handle(hal_handle, &hal_out) == EFW_ERR_INVALID_HANDLE);

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_module_register(&dependency_consumer_module) == EFW_OK);
    CHECK(efw_module_register(&dependency_provider_module) == EFW_OK);
    CHECK(efw_module_add_dependency(dependency_consumer_module.name,
                                    dependency_provider_module.name) == EFW_OK);
    CHECK(efw_dependency_count() == 1u);
    CHECK(efw_module_add_dependency(dependency_provider_module.name,
                                    dependency_consumer_module.name) == EFW_ERR_INVALID);
    CHECK(efw_dependency_count() == 1u);

    module_order_n = 0u;
    CHECK(efw_module_init_all() == EFW_OK);
    CHECK(module_order_n == 2u);
    CHECK(module_order_log[0] == provider_id);
    CHECK(module_order_log[1] == consumer_id);

    module_order_n = 0u;
    CHECK(efw_module_start_all() == EFW_OK);
    CHECK(module_order_n == 2u);
    CHECK(module_order_log[0] == provider_id);
    CHECK(module_order_log[1] == consumer_id);

    module_order_n = 0u;
    CHECK(efw_module_poll_all() == EFW_OK);
    CHECK(module_order_n == 2u);
    CHECK(module_order_log[0] == provider_id);
    CHECK(module_order_log[1] == consumer_id);

    module_order_n = 0u;
    CHECK(efw_module_stop_all() == EFW_OK);
    CHECK(module_order_n == 2u);
    CHECK(module_order_log[0] == consumer_id);
    CHECK(module_order_log[1] == provider_id);
    CHECK(efw_module_remove_dependency(dependency_consumer_module.name,
                                       dependency_provider_module.name) == EFW_OK);
    CHECK(efw_dependency_count() == 0u);
    CHECK(efw_module_unregister(dependency_consumer_module.name) == EFW_OK);
    CHECK(efw_module_unregister(dependency_provider_module.name) == EFW_OK);

    /* Capacity exhaustion is an explicit API boundary: the edge pool must
     * reject the first edge beyond its configured static storage. */
    {
        static char consumers[EFW_MAX_DEPENDENCY_EDGES + 1u][8];
        static char resources[EFW_MAX_DEPENDENCY_EDGES + 1u][8];
        static const char hex[] = "0123456789abcdef";

        CHECK(efw_test_init() == EFW_OK);
        for (size_t i = 0u; i < EFW_MAX_DEPENDENCY_EDGES + 1u; ++i) {
            consumers[i][0] = 'c';
            consumers[i][1] = hex[(i >> 12u) & 0x0Fu];
            consumers[i][2] = hex[(i >> 8u) & 0x0Fu];
            consumers[i][3] = hex[(i >> 4u) & 0x0Fu];
            consumers[i][4] = hex[i & 0x0Fu];
            consumers[i][5] = '\0';
            resources[i][0] = 'r';
            resources[i][1] = hex[(i >> 12u) & 0x0Fu];
            resources[i][2] = hex[(i >> 8u) & 0x0Fu];
            resources[i][3] = hex[(i >> 4u) & 0x0Fu];
            resources[i][4] = hex[i & 0x0Fu];
            resources[i][5] = '\0';
            CHECK(efw_dependency_add(
                      EFW_DEPENDENCY_CUSTOM, consumers[i],
                      EFW_DEPENDENCY_CUSTOM, resources[i]) ==
                  (i < EFW_MAX_DEPENDENCY_EDGES ? EFW_OK : EFW_ERR_FULL));
        }
        CHECK(efw_dependency_count() == EFW_MAX_DEPENDENCY_EDGES);
    }
    return 0;
}
