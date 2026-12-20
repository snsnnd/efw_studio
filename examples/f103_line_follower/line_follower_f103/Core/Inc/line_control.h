#ifndef LINE_CONTROL_H
#define LINE_CONTROL_H

#include <stdint.h>

/* 控制模块：消费循迹掩码，计算本模块的左右轮目标。 */
void LineControl_EfwUpdate(uint8_t mask);

#endif
