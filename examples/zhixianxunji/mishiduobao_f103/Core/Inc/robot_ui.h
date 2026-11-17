#ifndef ROBOT_UI_H
#define ROBOT_UI_H

#include <stdint.h>

#include "robot_context.h"

void RobotUi_Init(void);
void RobotUi_ServiceBuzzer(RobotContext *context);
void RobotUi_Beep(RobotContext *context, uint32_t milliseconds);
void RobotUi_UpdateLeds(const RobotContext *context);
void RobotUi_Update(RobotContext *context);
void RobotUi_EfwInit(void);
void RobotUi_EfwReady(void);
void RobotUi_EfwService(void);
void RobotUi_EfwUpdate(void);

#endif
