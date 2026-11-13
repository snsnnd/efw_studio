#include "app_config.h"
#include "line_controller.h"
#include "main.h"
#include "motor_control.h"

#if !SPEED_TUNE_STRAIGHT_MODE
static uint8_t LineActive(GPIO_TypeDef *port, uint16_t pin)
{
  return (HAL_GPIO_ReadPin(port, pin) == LINE_ACTIVE_STATE) ? 1U : 0U;
}

static int8_t ReadLineError(uint8_t *detected_count)
{
  int16_t weighted_sum = 0;
  uint8_t count = 0U;

  if (LineActive(L3_GPIO_Port, L3_Pin)) { weighted_sum -= 25; ++count; }
  if (LineActive(L2_GPIO_Port, L2_Pin)) { weighted_sum -= 18; ++count; }
  if (LineActive(L1_GPIO_Port, L1_Pin)) { weighted_sum -= 9; ++count; }
  if (LineActive(R1_GPIO_Port, R1_Pin)) { weighted_sum += 11; ++count; }
  if (LineActive(R2_GPIO_Port, R2_Pin)) { weighted_sum += 18; ++count; }
  if (LineActive(R3_GPIO_Port, R3_Pin)) { weighted_sum += 26; ++count; }

  *detected_count = count;
  if (count == 0U) return 0;
  return (int8_t)(weighted_sum / (int16_t)count);
}
#endif

void LineController_UpdateTargets(RobotContext *context)
{
#if !SPEED_TUNE_STRAIGHT_MODE
  uint8_t detected_count;
  int8_t error;
  int32_t difference_cps;
#endif
  int32_t base_cps;

#if SPEED_TUNE_STRAIGHT_MODE
  base_cps = context->speed_tune_target_cps_runtime;
  context->current_line_error = 0;
  context->left_target_cps = base_cps + context->left_target_trim_cps_runtime;
  context->right_target_cps = base_cps + context->right_target_trim_cps_runtime;
#else
  base_cps = (context->role == ROLE_POLICE) ? context->police_base_cps_runtime : context->thief_base_cps_runtime;
  error = ReadLineError(&detected_count);
  context->current_line_error = error;

  if (detected_count == 0U) {
    context->left_target_cps = base_cps + context->left_target_trim_cps_runtime;
    context->right_target_cps = base_cps + context->right_target_trim_cps_runtime;
  } else {
    difference_cps = (int32_t)error * context->line_diff_per_level_runtime;
    if (difference_cps > context->line_diff_max_runtime) difference_cps = context->line_diff_max_runtime;
    if (difference_cps < -context->line_diff_max_runtime) difference_cps = -context->line_diff_max_runtime;
    context->left_target_cps = base_cps + difference_cps + context->left_target_trim_cps_runtime;
    context->right_target_cps = base_cps - difference_cps + context->right_target_trim_cps_runtime;
  }
#endif

  if (context->left_target_cps > context->target_cps_max_runtime) context->left_target_cps = context->target_cps_max_runtime;
  if (context->left_target_cps < context->target_cps_min_runtime) context->left_target_cps = context->target_cps_min_runtime;
  if (context->right_target_cps > context->target_cps_max_runtime) context->right_target_cps = context->target_cps_max_runtime;
  if (context->right_target_cps < context->target_cps_min_runtime) context->right_target_cps = context->target_cps_min_runtime;
}

/* @efw.function type=control.line label="循迹目标计算" */
void LineController_EfwUpdate(void)
{
  RobotContext *context = RobotContext_Global();
  if (context->state == ROBOT_RUNNING) LineController_UpdateTargets(context);
  else MotorControl_Stop(context);
}
