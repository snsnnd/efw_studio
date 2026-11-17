#ifndef ENCODER_H
#define ENCODER_H

#include "robot_context.h"

void Encoder_Init(RobotContext *context);
void Encoder_Update(RobotContext *context);
void Encoder_EfwInit(void);
void Encoder_EfwUpdate(void);

#endif
