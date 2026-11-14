/**
 * @file    imu.c
 * @brief   IMU 传感器读取 —— 对 efw_sensor_read_handle() 的类型安全包装
 *
 * 本文件由 EFW_ENABLE_SENSOR && EFW_ENABLE_SENSOR_IMU 双开关控制。
 * efw_imu_read_handle() 仅做类型检查和参数校验，实际读取委托给传感器注册表中的 read 回调。
 */

#include "efw/core/config.h"
#include "efw/device/sensor.h"
#include "efw/device/sensor/imu.h"

#if EFW_ENABLE_SENSOR && EFW_ENABLE_SENSOR_IMU  /**< 双开关 */

/**
 * @brief 按 handle 读取 IMU 传感器数据
 *
 * 编译期确保 out 是 efw_imu_data_t*，运行期不做字符串查找。
 *
 * @param handle 配置期解析得到的 IMU 传感器 handle
 * @param out    输出数据指针 (efw_imu_data_t*)，不能为空
 * @return EFW_OK 成功, EFW_ERR_INVALID out 为空, 其他错误来自底层 read
 */
efw_status_t efw_imu_read_handle(efw_sensor_handle_t handle, efw_imu_data_t *out) {
    if (!out) return EFW_ERR_INVALID;
    return efw_sensor_read_handle(handle, out, (uint16_t)sizeof(*out));
}

#endif /* EFW_ENABLE_SENSOR && EFW_ENABLE_SENSOR_IMU */
