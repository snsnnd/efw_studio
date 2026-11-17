#ifndef ROBOT_INPUT_H
#define ROBOT_INPUT_H

#include <stdint.h>

#define ROBOT_INPUT_ROLE   (1U << 0)
#define ROBOT_INPUT_START  (1U << 1)
#define ROBOT_INPUT_PAUSE  (1U << 2)
#define ROBOT_INPUT_RESET  (1U << 3)

void RobotInput_Init(void);
void RobotInput_EfwInit(void);
uint8_t RobotInput_Poll(void);

#endif
