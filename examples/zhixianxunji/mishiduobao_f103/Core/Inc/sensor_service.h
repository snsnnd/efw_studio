#ifndef SENSOR_SERVICE_H
#define SENSOR_SERVICE_H

#include <stdint.h>

uint8_t SensorService_Init(void);
void SensorService_Update(uint32_t elapsed_ms);
void SensorService_EfwInit(void);
void SensorService_EfwUpdate(void);
void SensorService_ResetYaw(void);
uint8_t SensorService_IsAvailable(void);
int32_t SensorService_GetYawMilliDeg(void);

#endif
