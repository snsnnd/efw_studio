#include "mpu6050.h"
#include "app_config.h"
#include "i2c.h"

#define MPU6050_ADDRESS       (MPU6050_I2C_ADDRESS_7BIT << 1)
#define MPU6050_SMPLRT_DIV    0x19U
#define MPU6050_CONFIG        0x1AU
#define MPU6050_GYRO_CONFIG   0x1BU
#define MPU6050_GYRO_ZOUT_H   0x47U
#define MPU6050_PWR_MGMT_1    0x6BU
#define MPU6050_WHO_AM_I      0x75U

static uint8_t mpu6050_available;
static int32_t gyro_z_bias_raw;
static int32_t gyro_z_mdps;
static int32_t yaw_mdeg;

static HAL_StatusTypeDef MPU6050_Write(uint8_t reg, uint8_t value)
{
  return HAL_I2C_Mem_Write(&hi2c1,
                           MPU6050_ADDRESS,
                           reg,
                           I2C_MEMADD_SIZE_8BIT,
                           &value,
                           1U,
                           20U);
}

static HAL_StatusTypeDef MPU6050_Read(uint8_t reg, uint8_t *data, uint16_t length)
{
  return HAL_I2C_Mem_Read(&hi2c1,
                          MPU6050_ADDRESS,
                          reg,
                          I2C_MEMADD_SIZE_8BIT,
                          data,
                          length,
                          20U);
}

uint8_t MPU6050_Init(void)
{
  uint8_t who_am_i;
  uint8_t raw_data[2];
  int32_t bias_sum = 0;
  uint16_t sample;

  mpu6050_available = 0U;
  gyro_z_bias_raw = 0;
  gyro_z_mdps = 0;
  yaw_mdeg = 0;

  if (HAL_I2C_IsDeviceReady(&hi2c1, MPU6050_ADDRESS, 3U, 20U) != HAL_OK) return 0U;
  if (MPU6050_Read(MPU6050_WHO_AM_I, &who_am_i, 1U) != HAL_OK) return 0U;
  if ((who_am_i & 0x7EU) != 0x68U) return 0U;

  if (MPU6050_Write(MPU6050_PWR_MGMT_1, 0x01U) != HAL_OK) return 0U;
  HAL_Delay(50U);
  if (MPU6050_Write(MPU6050_SMPLRT_DIV, 9U) != HAL_OK) return 0U;
  if (MPU6050_Write(MPU6050_CONFIG, 0x03U) != HAL_OK) return 0U;
  if (MPU6050_Write(MPU6050_GYRO_CONFIG, 0x08U) != HAL_OK) return 0U;

  /* Keep the car still during this short gyro zero-bias calibration. */
  for (sample = 0U; sample < MPU6050_CALIBRATION_SAMPLES; ++sample) {
    if (MPU6050_Read(MPU6050_GYRO_ZOUT_H, raw_data, 2U) != HAL_OK) return 0U;
    bias_sum += (int16_t)(((uint16_t)raw_data[0] << 8) | raw_data[1]);
    HAL_Delay(2U);
  }

  gyro_z_bias_raw = bias_sum / (int32_t)MPU6050_CALIBRATION_SAMPLES;
  mpu6050_available = 1U;
  return 1U;
}

uint8_t MPU6050_IsAvailable(void)
{
  return mpu6050_available;
}

uint8_t MPU6050_Update(uint32_t elapsed_ms)
{
  uint8_t raw_data[2];
  int32_t raw_z;

  if (mpu6050_available == 0U) return 0U;
  if (MPU6050_Read(MPU6050_GYRO_ZOUT_H, raw_data, 2U) != HAL_OK) {
    mpu6050_available = 0U;
    gyro_z_mdps = 0;
    return 0U;
  }

  raw_z = (int16_t)(((uint16_t)raw_data[0] << 8) | raw_data[1]);
  raw_z -= gyro_z_bias_raw;

  /* +/-500 dps range: 65.5 LSB/(deg/s), result is milli-degrees/s. */
  gyro_z_mdps = (raw_z * 2000L) / 131L;
  gyro_z_mdps *= MPU6050_GYRO_Z_SIGN;
  yaw_mdeg += (gyro_z_mdps * (int32_t)elapsed_ms) / 1000L;

  if (yaw_mdeg > 180000L) yaw_mdeg -= 360000L;
  if (yaw_mdeg < -180000L) yaw_mdeg += 360000L;
  return 1U;
}

void MPU6050_ResetYaw(void)
{
  yaw_mdeg = 0;
}

int32_t MPU6050_GetYawMilliDeg(void)
{
  return yaw_mdeg;
}

int32_t MPU6050_GetGyroZMilliDps(void)
{
  return gyro_z_mdps;
}
