/*
 * Sensor/Actuator 多 IO 绑定契约测试：
 *   主 IO + 附加 IO 均建立依赖边；注销时依赖边全部清除；
 *   附加 IO 数量越界与空洞绑定被拒绝。
 */

#include <stdio.h>
#include "efw/efw.h"
#include "efw/devices.h"
#include "efw/io.h"
#include "internal/device_internal.h"
#include "efw_test_init.h"

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            fprintf(stderr, "check failed at line %d: %s\n", __LINE__, #condition); \
            return 1; \
        } \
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

static const efw_hal_ops_t multi_hal = {
    .base = { "multi_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_GPIO,
    0u,
    0,
    hal_read,
    hal_write,
    hal_ioctl,
    0
};

static const efw_comm_ops_t multi_comm = {
    { "multi_comm", EFW_IO_KIND_COMM, 0 },
    EFW_COMM_UART,
    "multi_hal",
    0,
    0,
    comm_send,
    comm_recv
};

static efw_sensor_ops_t multi_sensor = {
    { .name = "multi_sensor", .kind = EFW_DEVICE_KIND_SENSOR },
    EFW_SENSOR_CUSTOM,
    1u,
    sensor_read
};

int main(void)
{
    efw_hal_handle_t hal;
    efw_comm_handle_t comm;

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_hal_register(&multi_hal) == EFW_OK);
    CHECK(efw_comm_register(&multi_comm) == EFW_OK);
    CHECK(efw_hal_get_handle("multi_hal", &hal) == EFW_OK);
    CHECK(efw_comm_get_handle("multi_comm", &comm) == EFW_OK);

    multi_sensor.base.io = efw_io_handle_from_hal(hal);
    multi_sensor.base.extra_io[0] = efw_io_handle_from_comm(comm);
    multi_sensor.base.extra_io_count = 1u;
    CHECK(efw_sensor_register(&multi_sensor) == EFW_OK);
    CHECK(efw_dependency_has_edge(EFW_DEPENDENCY_SENSOR, "multi_sensor",
                                   EFW_DEPENDENCY_HAL, "multi_hal"));
    CHECK(efw_dependency_has_edge(EFW_DEPENDENCY_SENSOR, "multi_sensor",
                                   EFW_DEPENDENCY_COMM, "multi_comm"));

    CHECK(efw_sensor_unregister("multi_sensor") == EFW_OK);
    CHECK(!efw_dependency_has_edge(EFW_DEPENDENCY_SENSOR, "multi_sensor",
                                    EFW_DEPENDENCY_HAL, "multi_hal"));
    CHECK(!efw_dependency_has_edge(EFW_DEPENDENCY_SENSOR, "multi_sensor",
                                    EFW_DEPENDENCY_COMM, "multi_comm"));

    multi_sensor.base.extra_io_count = EFW_MAX_DEVICE_EXTRA_IO + 1u;
    CHECK(efw_sensor_register(&multi_sensor) == EFW_ERR_RANGE);

    multi_sensor.base.extra_io_count = 2u;
    multi_sensor.base.extra_io[1] = 0u;
    CHECK(efw_sensor_register(&multi_sensor) == EFW_ERR_INVALID);
    return 0;
}
