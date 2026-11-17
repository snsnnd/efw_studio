#ifndef EFW_STM32_BSP_H
#define EFW_STM32_BSP_H

#include <stdint.h>
#include "efw/core/common.h"

/**
 * @brief Initialize the HAL registry and register board peripherals.
 *
 * Must be called after efw_app_prepare() and before efw_app_start(), while
 * the application runtime is still CONFIGURING.
 */
efw_status_t efw_stm32_bsp_init(void);

uint8_t efw_stm32_bsp_uart3_dma_rx_pending(void);
uint8_t efw_stm32_bsp_uart3_dma_tx_pending(void);
void efw_stm32_bsp_uart3_dma_rx_complete(void);
void efw_stm32_bsp_uart3_dma_tx_complete(void);
void efw_stm32_bsp_uart3_dma_error(void);

#endif
