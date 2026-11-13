#ifndef EFW_MESSAGES_H
#define EFW_MESSAGES_H

#include <stdint.h>

#include "robot_context.h"
#include "sensor_service.h"

typedef struct {
  int32_t yaw_mdeg;
  int32_t left_speed_cps;
  int32_t right_speed_cps;
} SensorSample;

typedef struct {
  int32_t left_target_cps;
  int32_t right_target_cps;
} MotorCommand;

typedef struct {
  RobotRole role;
  RobotState state;
  int8_t current_line_error;
  int32_t yaw_mdeg;
  int32_t left_speed_cps;
  int32_t right_speed_cps;
  int32_t left_target_cps;
  int32_t right_target_cps;
  int16_t left_pwm_command;
  int16_t right_pwm_command;
} RobotStatus;

static inline void Efw_SensorSample_FromContext(SensorSample *message, const RobotContext *context)
{
  message->yaw_mdeg = context->yaw_mdeg;
  message->left_speed_cps = context->left_speed_cps;
  message->right_speed_cps = context->right_speed_cps;
}

static inline void Efw_SensorSample_ToContext(const SensorSample *message, RobotContext *context)
{
  context->yaw_mdeg = message->yaw_mdeg;
  context->left_speed_cps = message->left_speed_cps;
  context->right_speed_cps = message->right_speed_cps;
}

static inline void Efw_MotorCommand_FromContext(MotorCommand *message, const RobotContext *context)
{
  message->left_target_cps = context->left_target_cps;
  message->right_target_cps = context->right_target_cps;
}

static inline void Efw_MotorCommand_ToContext(const MotorCommand *message, RobotContext *context)
{
  context->left_target_cps = message->left_target_cps;
  context->right_target_cps = message->right_target_cps;
}

static inline void Efw_RobotStatus_FromContext(RobotStatus *message, const RobotContext *context)
{
  message->role = context->role;
  message->state = context->state;
  message->current_line_error = context->current_line_error;
  message->yaw_mdeg = context->yaw_mdeg;
  message->left_speed_cps = context->left_speed_cps;
  message->right_speed_cps = context->right_speed_cps;
  message->left_target_cps = context->left_target_cps;
  message->right_target_cps = context->right_target_cps;
  message->left_pwm_command = context->left_pwm_command;
  message->right_pwm_command = context->right_pwm_command;
}

static inline void Efw_RobotStatus_ToContext(const RobotStatus *message, RobotContext *context)
{
  context->role = message->role;
  context->state = message->state;
  context->current_line_error = message->current_line_error;
  context->yaw_mdeg = message->yaw_mdeg;
  context->left_speed_cps = message->left_speed_cps;
  context->right_speed_cps = message->right_speed_cps;
  context->left_target_cps = message->left_target_cps;
  context->right_target_cps = message->right_target_cps;
  context->left_pwm_command = message->left_pwm_command;
  context->right_pwm_command = message->right_pwm_command;
}

#endif
