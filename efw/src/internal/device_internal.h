#ifndef EFW_INTERNAL_DEVICE_H
#define EFW_INTERNAL_DEVICE_H

/**
 * @file    device_internal.h
 * @brief   配置期与内置驱动使用的 Sensor/Actuator 名称操作。
 *
 * 运行期访问使用 public handle API；名称只在注册、绑定校验和注销时使用。
 */

#include "efw/device/actuator.h"
#include "efw/device/sensor.h"

/** @brief 按名称获取传感器描述。 */
efw_status_t efw_sensor_get(const char *name, const efw_sensor_ops_t **out_ops);
/** @brief 从注册表移除传感器。 */
efw_status_t efw_sensor_unregister(const char *name);
/** @brief 解析传感器绑定到的 HAL。 */
efw_status_t efw_sensor_bind_hal(const char *sensor_name, const efw_hal_ops_t **out_hal);
/** @brief 解析传感器绑定到的 COMM。 */
efw_status_t efw_sensor_bind_comm(const char *sensor_name, const efw_comm_ops_t **out_comm);
/** @brief 按名称调用传感器可选 init 回调。 */
efw_status_t efw_sensor_init_device(const char *name);
/** @brief 按名称调用传感器 read 回调。 */
efw_status_t efw_sensor_read(const char *name, void *out, uint16_t out_size);

/** @brief 按名称获取执行器描述。 */
efw_status_t efw_actuator_get(const char *name, const efw_actuator_ops_t **out_ops);
/** @brief 从注册表移除执行器。 */
efw_status_t efw_actuator_unregister(const char *name);
/** @brief 解析执行器绑定到的 HAL。 */
efw_status_t efw_actuator_bind_hal(const char *actuator_name, const efw_hal_ops_t **out_hal);
/** @brief 解析执行器绑定到的 COMM。 */
efw_status_t efw_actuator_bind_comm(const char *actuator_name, const efw_comm_ops_t **out_comm);
/** @brief 按名称调用执行器可选 init 回调。 */
efw_status_t efw_actuator_init_device(const char *name);
/** @brief 按名称调用执行器可选 enable 回调。 */
efw_status_t efw_actuator_enable(const char *name);
/** @brief 按名称调用执行器可选 disable 回调。 */
efw_status_t efw_actuator_disable(const char *name);
/** @brief 按名称调用执行器 write 回调。 */
efw_status_t efw_actuator_write(const char *name, const void *cmd, uint16_t cmd_size);

#endif
