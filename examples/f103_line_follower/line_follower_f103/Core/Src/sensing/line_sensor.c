#include "app_config.h"
#include "line_sensor.h"
#include "main.h"
#include "sensing_context.h"

static uint8_t LineActive(GPIO_TypeDef *port, uint16_t pin)
{
  return (HAL_GPIO_ReadPin(port, pin) == LINE_ACTIVE_STATE) ? 1U : 0U;
}

/* @efw.function type=system.action label="初始化循迹模块" */
void LineSensor_EfwInit(void)
{
  SensingContext_Init();
}

/* @efw.function type=car.line_sensor label="采样六路循迹" */
uint8_t LineSensor_EfwUpdate(void)
{
  SensingContext *context = SensingContext_Global();
  uint8_t mask = 0U;

  if (LineActive(L3_GPIO_Port, L3_Pin)) mask |= (1U << 0);
  if (LineActive(L2_GPIO_Port, L2_Pin)) mask |= (1U << 1);
  if (LineActive(L1_GPIO_Port, L1_Pin)) mask |= (1U << 2);
  if (LineActive(R1_GPIO_Port, R1_Pin)) mask |= (1U << 3);
  if (LineActive(R2_GPIO_Port, R2_Pin)) mask |= (1U << 4);
  if (LineActive(R3_GPIO_Port, R3_Pin)) mask |= (1U << 5);

  context->line_mask = mask;
  return mask;
}
