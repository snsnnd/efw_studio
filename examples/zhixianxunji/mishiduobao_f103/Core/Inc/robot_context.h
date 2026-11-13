#ifndef ROBOT_CONTEXT_H
#define ROBOT_CONTEXT_H

#include <stdint.h>

typedef enum {
  ROLE_POLICE = 0,
  ROLE_THIEF
} RobotRole;

typedef enum {
  ROBOT_READY = 0,
  ROBOT_RUNNING,
  ROBOT_PAUSED
} RobotState;

typedef struct RobotContext {
  RobotRole role;
  RobotState state;
  int32_t yaw_mdeg;
  int8_t current_line_error;
  int32_t left_speed_cps;
  int32_t right_speed_cps;
  int32_t left_target_cps;
  int32_t right_target_cps;
  int16_t left_pwm_command;
  int16_t right_pwm_command;
  int16_t left_encoder_previous;
  int16_t right_encoder_previous;
  int32_t police_base_cps_runtime;
  int32_t thief_base_cps_runtime;
  int32_t line_diff_per_level_runtime;
  int32_t line_diff_max_runtime;
  int32_t target_cps_min_runtime;
  int32_t target_cps_max_runtime;
  int32_t left_target_trim_cps_runtime;
  int32_t right_target_trim_cps_runtime;
  int32_t speed_tune_target_cps_runtime;
  int32_t left_speed_base_pwm_runtime;
  int32_t right_speed_base_pwm_runtime;
  uint32_t buzzer_deadline;
  volatile int32_t vofa_command_status;
} RobotContext;

void RobotContext_Init(RobotContext *context);
RobotContext *RobotContext_Global(void);

#endif
