#ifndef EFW_DEVICE_BASE_H
#define EFW_DEVICE_BASE_H

/**
 * @file device_base.h
 * @brief Device 层基类：Sensor 与 Actuator 共用的身份、IO 绑定与生命周期。
 */

#include "efw/core/common.h"
#include "efw/core/config.h"
#include "efw/core/handle.h"
#include "efw/io_base.h"

typedef enum {
    EFW_DEVICE_KIND_SENSOR = 0,
    EFW_DEVICE_KIND_ACTUATOR
} efw_device_kind_t;

typedef struct {
    const char *name;
    efw_device_kind_t kind;
    efw_io_handle_t io; /**< 主 IO 绑定；0 表示纯软件设备 */
    uint8_t extra_io_count; /**< 实际使用的 extra_io 数量，0..EFW_MAX_DEVICE_EXTRA_IO */
    /** 附加 IO（如编码器另一相、串口传感器中断脚）；注册前按 extra_io_count 赋值 */
    efw_io_handle_t extra_io[EFW_MAX_DEVICE_EXTRA_IO];
    void *ctx;
    efw_status_t (*init)(void *ctx);
    efw_status_t (*deinit)(void *ctx);
} efw_device_base_t;

_Static_assert(EFW_MAX_DEVICE_EXTRA_IO >= 1,
               "EFW_MAX_DEVICE_EXTRA_IO must be at least 1");

typedef efw_handle_t efw_device_handle_t;

typedef efw_handle_t efw_sensor_handle_t;
typedef efw_handle_t efw_actuator_handle_t;

static inline efw_device_handle_t efw_device_handle_from_sensor(efw_sensor_handle_t handle)
{
    return handle;
}

static inline efw_device_handle_t efw_device_handle_from_actuator(efw_actuator_handle_t handle)
{
    return handle;
}

static inline efw_sensor_handle_t efw_device_handle_to_sensor(efw_device_handle_t handle)
{
    return handle;
}

static inline efw_actuator_handle_t efw_device_handle_to_actuator(efw_device_handle_t handle)
{
    return handle;
}

#endif
