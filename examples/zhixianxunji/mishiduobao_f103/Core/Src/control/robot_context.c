#include "robot_context.h"

static RobotContext *global_context;

void RobotContext_Init(RobotContext *context)
{
  global_context = context;
  context->role = ROLE_POLICE;
  context->state = ROBOT_READY;
  context->yaw_mdeg = 0;
  context->current_line_error = 0;
  context->left_speed_cps = 0;
  context->right_speed_cps = 0;
  context->left_target_cps = 0;
  context->right_target_cps = 0;
  context->left_pwm_command = 0;
  context->right_pwm_command = 0;
  context->left_encoder_previous = 0;
  context->right_encoder_previous = 0;
  context->police_base_cps_runtime = 0;
  context->thief_base_cps_runtime = 0;
  context->line_diff_per_level_runtime = 0;
  context->line_diff_max_runtime = 0;
  context->target_cps_min_runtime = 0;
  context->target_cps_max_runtime = 0;
  context->left_target_trim_cps_runtime = 0;
  context->right_target_trim_cps_runtime = 0;
  context->speed_tune_target_cps_runtime = 0;
  context->left_speed_base_pwm_runtime = 0;
  context->right_speed_base_pwm_runtime = 0;
  context->buzzer_deadline = 0U;
  context->vofa_command_status = 0;
}

RobotContext *RobotContext_Global(void)
{
  return global_context;
}
