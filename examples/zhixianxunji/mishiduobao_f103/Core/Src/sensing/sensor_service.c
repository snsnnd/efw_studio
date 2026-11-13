#include "app_config.h"
#include "mpu6050.h"
#include "robot_context.h"
#include "sensor_service.h"

uint8_t SensorService_Init(void)
{
  return MPU6050_Init();
}

void SensorService_Update(uint32_t elapsed_ms)
{
  (void)MPU6050_Update(elapsed_ms);
}

/* @efw.function type=system.action label="MPU6050 初始化" */
void SensorService_EfwInit(void)
{
  (void)SensorService_Init();
}

/* @efw.function type=sensor.imu label="姿态采样" */
void SensorService_EfwUpdate(void)
{
  RobotContext *context = RobotContext_Global();
  SensorService_Update(CONTROL_PERIOD_MS);
  context->yaw_mdeg = SensorService_GetYawMilliDeg();
}

void SensorService_ResetYaw(void)
{
  MPU6050_ResetYaw();
}

uint8_t SensorService_IsAvailable(void)
{
  return MPU6050_IsAvailable();
}

int32_t SensorService_GetYawMilliDeg(void)
{
  return MPU6050_GetYawMilliDeg();
}
