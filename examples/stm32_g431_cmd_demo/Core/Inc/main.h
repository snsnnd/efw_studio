#ifndef EFW_G431_CMD_DEMO_MAIN_H
#define EFW_G431_CMD_DEMO_MAIN_H

#include "stm32g4xx_hal.h"

#include <stdint.h>

extern ADC_HandleTypeDef hadc1;
extern DMA_HandleTypeDef hdma_adc1;
extern TIM_HandleTypeDef htim6;
extern UART_HandleTypeDef huart1;

void SystemClock_Config(void);
void MX_DMA_Init(void);
void MX_ADC1_Init(void);
void MX_TIM6_Init(void);
void MX_USART1_UART_Init(void);
void Error_Handler(void);

#endif /* EFW_G431_CMD_DEMO_MAIN_H */
