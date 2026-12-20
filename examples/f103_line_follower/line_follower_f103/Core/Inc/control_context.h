#ifndef CONTROL_CONTEXT_H
#define CONTROL_CONTEXT_H

#include <stdint.h>

/* 控制模块内部共享数据；其他模块不能直接访问。 */
typedef struct {
  uint8_t line_mask;
  int16_t left_pwm;
  int16_t right_pwm;
} ControlContext;

void ControlContext_Init(void);
ControlContext *ControlContext_Global(void);

#endif
