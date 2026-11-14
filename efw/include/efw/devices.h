#ifndef EFW_DEVICES_H
#define EFW_DEVICES_H

/**
 * @file devices.h
 * @brief 设备层聚合入口：Sensor 与 Actuator。
 *
 * 设备层在 IO 句柄之上提供带物理语义的能力，不直接操作寄存器。
 */

#include "efw/core/config.h"
#include "efw/io.h"
#include "efw/device_base.h"

#if EFW_ENABLE_SENSOR
#include "efw/device/sensor.h"
#if EFW_ENABLE_SENSOR_LINE_TRACKING
#include "efw/device/sensor/line_tracking.h"
#endif
#if EFW_ENABLE_SENSOR_IMU
#include "efw/device/sensor/imu.h"
#endif
#if EFW_ENABLE_SENSOR_ENCODER
#include "efw/device/sensor/encoder.h"
#endif
#if EFW_ENABLE_SENSOR_ULTRASONIC
#include "efw/device/sensor/ultrasonic.h"
#endif
#if EFW_ENABLE_SENSOR_CUSTOM
#include "efw/device/sensor/custom.h"
#endif
#endif

#if EFW_ENABLE_ACTUATOR
#include "efw/device/actuator.h"
#if EFW_ENABLE_ACTUATOR_MOTOR
#include "efw/device/actuator/motor.h"
#endif
#endif

#endif
