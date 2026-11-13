#ifndef TELEMETRY_H
#define TELEMETRY_H

#include "robot_context.h"

void Telemetry_Init(RobotContext *context);
void Telemetry_Process(RobotContext *context);
void Telemetry_Update(const RobotContext *context);

#endif
