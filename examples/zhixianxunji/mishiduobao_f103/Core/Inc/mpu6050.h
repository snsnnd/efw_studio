#ifndef MPU6050_H
#define MPU6050_H

#include "main.h"

uint8_t MPU6050_Init(void);
uint8_t MPU6050_IsAvailable(void);
uint8_t MPU6050_Update(uint32_t elapsed_ms);
void MPU6050_ResetYaw(void);
int32_t MPU6050_GetYawMilliDeg(void);
int32_t MPU6050_GetGyroZMilliDps(void);

#endif
