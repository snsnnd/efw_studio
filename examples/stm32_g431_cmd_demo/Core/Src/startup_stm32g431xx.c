#include <stdint.h>

#include "stm32g431xx.h"

extern uint32_t _estack;
extern uint32_t _sidata;
extern uint32_t _sdata;
extern uint32_t _edata;
extern uint32_t _sbss;
extern uint32_t _ebss;

extern void SystemInit(void);
extern int main(void);
extern void SysTick_Handler(void);
extern void USART1_IRQHandler(void);
extern void DMA1_Channel1_IRQHandler(void);
extern void TIM6_DAC_IRQHandler(void);

void Default_Handler(void)
{
    while (1) {
    }
}

void Reset_Handler(void)
{
    uint32_t *source = &_sidata;
    uint32_t *destination = &_sdata;

    SystemInit();
    while (destination < &_edata) *destination++ = *source++;
    destination = &_sbss;
    while (destination < &_ebss) *destination++ = 0u;

    (void)main();
    while (1) {
    }
}

__attribute__((section(".isr_vector"), used))
const uintptr_t g_isr_vector[128] = {
    [0 ... 127] = (uintptr_t)Default_Handler,
    [0] = (uintptr_t)&_estack,
    [1] = (uintptr_t)Reset_Handler,
    [16 + SysTick_IRQn] = (uintptr_t)SysTick_Handler,
    [16 + USART1_IRQn] = (uintptr_t)USART1_IRQHandler,
    [16 + DMA1_Channel1_IRQn] = (uintptr_t)DMA1_Channel1_IRQHandler,
    [16 + TIM6_DAC_IRQn] = (uintptr_t)TIM6_DAC_IRQHandler
};
