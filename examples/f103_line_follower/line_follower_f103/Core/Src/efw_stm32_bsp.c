#include "efw_stm32_bsp.h"

efw_status_t efw_stm32_bsp_init(void)
{
  /* 本示例只使用 GPIO 与 TIM3 PWM，没有需要注册到 EFW HAL 的外设。 */
  return EFW_OK;
}
