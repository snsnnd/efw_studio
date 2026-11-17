#include "efw_stm32_bsp.h"

#include "usart.h"
#include "efw/efw.h"
#include "efw/hal/hal.h"
#include "efw/hal/hal_adapter.h"

static efw_hal_uart_t efw_uart3;

static const efw_hal_async_ops_t efw_uart3_async_ops = {
  efw_hal_uart_async_start,
  efw_hal_uart_async_cancel
};

static const efw_hal_ops_t efw_uart3_ops = {
  .base = {
    .name = "uart3",
    .kind = EFW_IO_KIND_HAL,
    .ctx = &efw_uart3
  },
  .type = EFW_HAL_UART,
  .bus_id = 3U,
  .async = &efw_uart3_async_ops
};

efw_status_t efw_stm32_bsp_init(void)
{
  efw_status_t status;

  status = efw_hal_registry_init();
  if (status != EFW_OK) return status;

  status = efw_hal_uart_init(&efw_uart3, "uart3", huart3.Init.BaudRate);
  if (status != EFW_OK) return status;
  efw_uart3.huart = &huart3;

  return efw_hal_register(&efw_uart3_ops);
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
