#ifndef LINE_SENSOR_H
#define LINE_SENSOR_H

#include <stdint.h>

/* 循迹模块：初始化模块上下文、采样六路传感器并返回掩码。 */
void LineSensor_EfwInit(void);
uint8_t LineSensor_EfwUpdate(void);

#endif
