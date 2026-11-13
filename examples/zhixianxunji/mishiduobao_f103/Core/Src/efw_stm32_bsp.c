#include "efw_stm32_bsp.h"

#include "efw_stm32_platform.h"
#include "usart.h"
#include "efw/efw.h"
#include "efw/hal/hal_adapter.h"

static efw_hal_uart_t efw_uart3;

static const efw_hal_async_ops_t efw_uart3_async_ops = {
  efw_hal_uart_async_start,
  efw_hal_uart_async_cancel
};

static const efw_hal_ops_t efw_uart3_ops = {
  "uart3",
  EFW_HAL_UART,
  3U,
  &efw_uart3,
  0,
  0,
  0,
  0,
  &efw_uart3_async_ops
};

static uint32_t efw_stm32_runtime_time_ms(void *user)
{
  (void)user;
  return efw_platform_time_ms();
}

#if EFW_ENABLE_SCHEDULER
static uint32_t efw_stm32_scheduler_time_us(void *user)
{
  (void)user;
  return efw_platform_time_us();
}
#endif

efw_status_t efw_stm32_bsp_init(void)
{
  efw_status_t status;

  status = efw_init();
  if (status != EFW_OK) return status;

  status = efw_platform_stm32_init();
  if (status != EFW_OK) return status;

  efw_app_set_time_provider(efw_stm32_runtime_time_ms, 0);

  status = efw_hal_uart_init(&efw_uart3, "uart3", huart3.Init.BaudRate);
  if (status != EFW_OK) return status;
  efw_uart3.huart = &huart3;

  status = efw_hal_register(&efw_uart3_ops);
  if (status != EFW_OK) return status;

#if EFW_ENABLE_SCHEDULER
  status = efw_scheduler_set_time_providers(efw_stm32_runtime_time_ms,
                                             efw_stm32_scheduler_time_us,
                                             0);
  if (status != EFW_OK) return status;
#endif

  return EFW_OK;
}

efw_status_t efw_stm32_bsp_start(void)
{
  efw_status_t status;

  status = efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN);
  if (status != EFW_OK) return status;
  return efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING);
}

static uint8_t efw_stm32_bsp_uart3_dma_pending(uint8_t direction)
{
  efw_platform_critical_state_t state;
  uint8_t pending;

  state = efw_platform_critical_enter();
  pending = (efw_uart3.async_request != 0) &&
            (efw_uart3.async_request->direction == direction);
  efw_platform_critical_exit(state);
  return pending;
}

uint8_t efw_stm32_bsp_uart3_dma_rx_pending(void)
{
  return efw_stm32_bsp_uart3_dma_pending(EFW_HAL_ASYNC_READ);
}

uint8_t efw_stm32_bsp_uart3_dma_tx_pending(void)
{
  return efw_stm32_bsp_uart3_dma_pending(EFW_HAL_ASYNC_WRITE);
}

void efw_stm32_bsp_uart3_dma_rx_complete(void)
{
  efw_hal_uart_dma_rx_complete(&efw_uart3);
}

void efw_stm32_bsp_uart3_dma_tx_complete(void)
{
  efw_hal_uart_dma_tx_complete(&efw_uart3);
}

void efw_stm32_bsp_uart3_dma_error(void)
{
  efw_hal_uart_dma_error(&efw_uart3);
}
