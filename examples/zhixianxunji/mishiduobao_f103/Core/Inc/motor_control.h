#ifndef MOTOR_CONTROL_H
#define MOTOR_CONTROL_H

#include "robot_context.h"

void MotorControl_Init(void);
void MotorControl_Stop(RobotContext *context);
void MotorControl_Update(RobotContext *context);
void MotorControl_EfwInit(void);
void MotorControl_EfwStop(void);
void MotorControl_EfwUpdate(void);

#endif
