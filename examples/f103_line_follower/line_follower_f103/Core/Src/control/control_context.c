#include "control_context.h"

static ControlContext control_context;

void ControlContext_Init(void)
{
  control_context.line_mask = 0U;
  control_context.left_pwm = 0;
  control_context.right_pwm = 0;
}

ControlContext *ControlContext_Global(void)
{
  return &control_context;
}
