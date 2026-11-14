#ifndef EFW_INTERNAL_DEVICE_H
#define EFW_INTERNAL_DEVICE_H

/**
 * @file    device_internal.h
 * @brief   配置期与绑定查询使用的 Sensor/Actuator 名称操作。
 *
 * 运行期访问一律使用 public handle API；本头文件不提供任何按名称的读写入口。
 */

#include "efw/core/dependency.h"
#include "efw/device/actuator.h"
#include "efw/device/sensor.h"

/** @brief 按名称获取传感器描述（配置期与绑定查询）。 */
efw_status_t efw_sensor_get(const char *name, const efw_sensor_ops_t **out_ops);
/** @brief 从注册表移除传感器。 */
efw_status_t efw_sensor_unregister(const char *name);
/** @brief 解析传感器绑定到的 HAL。 */
efw_status_t efw_sensor_bind_hal(const char *sensor_name, const efw_hal_ops_t **out_hal);
/** @brief 解析传感器绑定到的 COMM。 */
efw_status_t efw_sensor_bind_comm(const char *sensor_name, const efw_comm_ops_t **out_comm);

/** @brief 按名称获取执行器描述（配置期与绑定查询）。 */
efw_status_t efw_actuator_get(const char *name, const efw_actuator_ops_t **out_ops);
/** @brief 从注册表移除执行器。 */
efw_status_t efw_actuator_unregister(const char *name);
/** @brief 解析执行器绑定到的 HAL。 */
efw_status_t efw_actuator_bind_hal(const char *actuator_name, const efw_hal_ops_t **out_hal);
/** @brief 解析执行器绑定到的 COMM。 */
efw_status_t efw_actuator_bind_comm(const char *actuator_name, const efw_comm_ops_t **out_comm);

/** @brief 校验主 IO 与附加 IO 的数量/非零/tag；不查询注册表。 */
efw_status_t efw_device_io_validate(const efw_device_base_t *base);
/** @brief 为每个 IO 建立依赖边；任一失败时清空该设备的全部依赖边。 */
efw_status_t efw_device_io_link_dependencies(const efw_device_base_t *base,
                                             efw_dependency_kind_t dependent_kind);

#endif
