#include "app_config.h"
#include "control_context.h"
#include "line_control.h"

/* 六路位置权重：L3=-3, L2=-2, L1=-1, R1=+1, R2=+2, R3=+3。 */
static int16_t LineError(uint8_t mask)
{
  int16_t sum = 0;
  uint8_t count = 0U;

  if ((mask & (1U << 0)) != 0U) { sum -= 3; ++count; }
  if ((mask & (1U << 1)) != 0U) { sum -= 2; ++count; }
  if ((mask & (1U << 2)) != 0U) { sum -= 1; ++count; }
  if ((mask & (1U << 3)) != 0U) { sum += 1; ++count; }
  if ((mask & (1U << 4)) != 0U) { sum += 2; ++count; }
  if ((mask & (1U << 5)) != 0U) { sum += 3; ++count; }

  if (count == 0U) return 0;
  return (int16_t)(sum / (int16_t)count);
}

static int16_t ClampPwm(int32_t value)
{
  if (value > PWM_MAX) return PWM_MAX;
  if (value < 0) return 0;
  return (int16_t)value;
}

/* @efw.function type=car.line_control label="根据循迹掩码计算差速" */
void LineControl_EfwUpdate(uint8_t mask)
{
  ControlContext *context = ControlContext_Global();
  int16_t correction;

  context->line_mask = mask;
  if (mask == 0U) {
    context->left_pwm = 0;
    context->right_pwm = 0;
    return;
  }

  correction = (int16_t)(LineError(mask) * LINE_DIFF_PER_LEVEL);
  if (correction > LINE_DIFF_MAX) correction = LINE_DIFF_MAX;
  if (correction < -LINE_DIFF_MAX) correction = -LINE_DIFF_MAX;

  context->left_pwm = ClampPwm((int32_t)LINE_FOLLOW_PWM + correction);
  context->right_pwm = ClampPwm((int32_t)LINE_FOLLOW_PWM - correction);
}
