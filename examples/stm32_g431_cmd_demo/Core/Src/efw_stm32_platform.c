#include "efw_stm32_platform.h"

#include "main.h"
#include "target_watchdog.h"
#include "efw/platform/platform.h"

static efw_g431_perf_t *g_perf;
static uint32_t g_critical_depth;
static uint32_t g_critical_start;

__attribute__((used)) volatile efw_g431_safe_state_snapshot_t
    g_efw_g431_safe_state;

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

static uint32_t efw_stm32_cycle_counter(void *user)
{
    (void)user;
    return efw_g431_cycles();
}

static efw_platform_critical_state_t efw_stm32_critical_enter(void *user)
{
    efw_platform_critical_state_t state;

    (void)user;
    state = __get_PRIMASK();
    if (g_critical_depth == 0u && g_perf && g_perf->dwt_enabled) {
        g_critical_start = efw_g431_cycles();
    }
    if (g_critical_depth != UINT32_MAX) ++g_critical_depth;
    __disable_irq();
    return state;
}

static void efw_stm32_critical_exit(void *user,
                                    efw_platform_critical_state_t state)
{
    (void)user;
    if (g_critical_depth != 0u) {
        --g_critical_depth;
        if (g_critical_depth == 0u && g_perf && g_perf->dwt_enabled) {
            efw_g431_perf_record_critical(g_perf,
                                          efw_g431_cycles() - g_critical_start);
        }
    }
    __set_PRIMASK(state);
}

static void efw_stm32_memory_barrier(void *user)
{
    (void)user;
    __DMB();
}

static bool efw_stm32_in_isr(void *user)
{
    (void)user;
    return __get_IPSR() != 0U;
}

static efw_status_t efw_stm32_fault_action(efw_platform_fault_action_t action,
                                           void *user)
{
    HAL_StatusTypeDef timer_status;
    HAL_StatusTypeDef adc_status;
    efw_status_t status;

    (void)user;
    switch (action) {
    case EFW_PLATFORM_FAULT_SAFE_STATE:
        timer_status = HAL_TIM_Base_Stop_IT(&htim6);
        adc_status = HAL_ADC_Stop_DMA(&hadc1);
        HAL_NVIC_DisableIRQ(TIM6_DAC_IRQn);
        HAL_NVIC_DisableIRQ(DMA1_Channel1_IRQn);
        status = (timer_status == HAL_OK && adc_status == HAL_OK) ?
            EFW_OK : EFW_ERR_IO;
        if (g_efw_g431_safe_state.count != UINT32_MAX) {
            ++g_efw_g431_safe_state.count;
        }
        g_efw_g431_safe_state.last_status = status;
        g_efw_g431_safe_state.tim6_cr1 = TIM6->CR1;
        g_efw_g431_safe_state.adc1_cr = ADC1->CR;
        g_efw_g431_safe_state.dma1_ch1_ccr = DMA1_Channel1->CCR;
        g_efw_g431_safe_state.tim6_irq_enabled =
            NVIC_GetEnableIRQ(TIM6_DAC_IRQn);
        g_efw_g431_safe_state.dma1_ch1_irq_enabled =
            NVIC_GetEnableIRQ(DMA1_Channel1_IRQn);
        return status;
    case EFW_PLATFORM_FAULT_WATCHDOG_TRIP:
        return target_watchdog_trip();
    case EFW_PLATFORM_FAULT_REQUEST_RESET:
        NVIC_SystemReset();
        return EFW_ERR_IO;
    default:
        return EFW_ERR_INVALID;
    }
}

void efw_platform_stm32_bind_perf(efw_g431_perf_t *perf)
{
    g_perf = perf;
    g_critical_depth = 0u;
    g_critical_start = 0u;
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
        efw_stm32_cycle_counter,
        170000000u
    };

    return efw_platform_init(&ops);
}
