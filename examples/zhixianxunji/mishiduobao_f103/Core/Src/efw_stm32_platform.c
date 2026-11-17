#include "efw_stm32_platform.h"

#include "main.h"
#include "tim.h"
#include "efw/platform/platform.h"

static uint32_t efw_stm32_time_ms(void *user)
{
  (void)user;
  return HAL_GetTick();
}

static uint32_t efw_stm32_time_us(void *user)
{
  uint32_t milliseconds;
  uint32_t milliseconds_after;
  uint32_t load;
  uint32_t value;
  uint32_t cycles_per_us;

  (void)user;
  do {
    milliseconds = HAL_GetTick();
    load = SysTick->LOAD;
    value = SysTick->VAL;
    milliseconds_after = HAL_GetTick();
  } while (milliseconds != milliseconds_after);

  cycles_per_us = SystemCoreClock / 1000000U;
  if ((load == 0U) || (value > load) || (cycles_per_us == 0U)) {
    return milliseconds * 1000U;
  }
  return (milliseconds * 1000U) + ((load - value) / cycles_per_us);
}

static efw_platform_critical_state_t efw_stm32_critical_enter(void *user)
{
  efw_platform_critical_state_t state;

  (void)user;
  state = __get_PRIMASK();
  __disable_irq();
  return state;
}

static void efw_stm32_critical_exit(void *user,
                                    efw_platform_critical_state_t state)
{
  (void)user;
  __set_PRIMASK(state);
}

static void efw_stm32_memory_barrier(void *user)
{
  (void)user;
#if defined(__clang__)
  __DMB() /* armclang 的 __DMB 宏自带分号 */
#else
  __DMB();
#endif
}

static bool efw_stm32_in_isr(void *user)
{
  (void)user;
  return __get_IPSR() != 0U;
}

static efw_status_t efw_stm32_fault_action(efw_platform_fault_action_t action,
                                           void *user)
{
  HAL_StatusTypeDef left_status;
  HAL_StatusTypeDef right_status;

  (void)user;
  switch ((int)action) {
  case EFW_PLATFORM_FAULT_SAFE_STATE:
    __HAL_TIM_SET_COMPARE(&htim3, TIM_CHANNEL_3, 0U);
    __HAL_TIM_SET_COMPARE(&htim3, TIM_CHANNEL_4, 0U);
    left_status = HAL_TIM_PWM_Stop(&htim3, TIM_CHANNEL_3);
    right_status = HAL_TIM_PWM_Stop(&htim3, TIM_CHANNEL_4);
    HAL_GPIO_WritePin(AIN1_GPIO_Port, AIN1_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(AIN2_GPIO_Port, AIN2_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(BIN1_GPIO_Port, BIN1_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(BIN2_GPIO_Port, BIN2_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(STBY_GPIO_Port, STBY_Pin, GPIO_PIN_RESET);
    return (left_status == HAL_OK && right_status == HAL_OK) ?
      EFW_OK : EFW_ERR_IO;
  case EFW_PLATFORM_FAULT_WATCHDOG_TRIP:
    return EFW_ERR_UNSUPPORTED;
  case EFW_PLATFORM_FAULT_REQUEST_RESET:
    NVIC_SystemReset();
    /* fall through（NVIC_SystemReset 不返回） */
  default:
    return EFW_ERR_INVALID;
  }
}

efw_status_t efw_platform_stm32_init(void)
{
  static const efw_platform_ops_t ops = {
    efw_stm32_time_ms,
    efw_stm32_time_us,
    efw_stm32_critical_enter,
    efw_stm32_critical_exit,
    efw_stm32_memory_barrier,
    efw_stm32_in_isr,
    0,
    efw_stm32_fault_action,
    0,
    0
  };

  return efw_platform_init(&ops);
}
