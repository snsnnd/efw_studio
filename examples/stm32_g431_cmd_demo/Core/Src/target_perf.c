#include "target_perf.h"

#include "stm32g4xx_hal.h"

#include <limits.h>

static efw_g431_perf_t *g_perf;

uint32_t efw_g431_cycles(void)
{
    if (!g_perf || !g_perf->dwt_enabled) return 0u;
    return DWT->CYCCNT;
}

static void record_min_max(volatile uint32_t *min_value,
                           volatile uint32_t *max_value,
                           uint32_t value)
{
    if (value < *min_value) *min_value = value;
    if (value > *max_value) *max_value = value;
}

static void increment_saturating(volatile uint32_t *value)
{
    if (*value != UINT32_MAX) ++*value;
}

static uint32_t histogram_index(uint32_t value)
{
    uint32_t index = 0u;

    while (value > 1u && index < (EFW_G431_PERF_HISTOGRAM_BINS - 1u)) {
        value >>= 1u;
        ++index;
    }
    return index;
}

static void record_sample(efw_g431_perf_t *perf,
                          efw_g431_perf_metric_t metric,
                          uint32_t value)
{
    uint32_t index;

    if (!perf || metric >= EFW_G431_PERF_METRIC_COUNT) return;
    index = histogram_index(value);
    increment_saturating(&perf->sample_count[metric]);
    increment_saturating(&perf->histogram[metric][index]);
}

static uint32_t histogram_upper_bound(uint32_t index)
{
    if (index >= (EFW_G431_PERF_HISTOGRAM_BINS - 1u)) return UINT32_MAX;
    return (1u << (index + 1u)) - 1u;
}

void efw_g431_perf_init(efw_g431_perf_t *perf)
{
    if (!perf) return;

    *perf = (efw_g431_perf_t){0};
    perf->command_min_cycles = UINT32_MAX;
    perf->rx_irq_min_cycles = UINT32_MAX;
    perf->rx_irq_latency_min_cycles = UINT32_MAX;
    perf->queue_latency_min_cycles = UINT32_MAX;
    perf->core_hz = SystemCoreClock;

    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CYCCNT = 0u;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    perf->dwt_enabled = (DWT->CTRL & DWT_CTRL_CYCCNTENA_Msk) != 0u ? 1u : 0u;
    g_perf = perf;
}

void efw_g431_perf_record_command(efw_g431_perf_t *perf, uint32_t cycles)
{
    if (!perf || !perf->dwt_enabled) return;
    increment_saturating(&perf->command_count);
    record_min_max(&perf->command_min_cycles, &perf->command_max_cycles, cycles);
    record_sample(perf, EFW_G431_PERF_COMMAND, cycles);
}

void efw_g431_perf_record_rx_irq(efw_g431_perf_t *perf, uint32_t cycles)
{
    if (!perf || !perf->dwt_enabled) return;
    increment_saturating(&perf->rx_irq_count);
    record_min_max(&perf->rx_irq_min_cycles, &perf->rx_irq_max_cycles, cycles);
    record_sample(perf, EFW_G431_PERF_RX_IRQ, cycles);
}

void efw_g431_perf_record_rx_irq_latency(efw_g431_perf_t *perf,
                                         uint32_t cycles)
{
    if (!perf || !perf->dwt_enabled) return;
    increment_saturating(&perf->rx_irq_latency_count);
    record_min_max(&perf->rx_irq_latency_min_cycles,
                   &perf->rx_irq_latency_max_cycles,
                   cycles);
    record_sample(perf, EFW_G431_PERF_RX_IRQ_LATENCY, cycles);
}

void efw_g431_perf_record_queue_latency(efw_g431_perf_t *perf,
                                        uint32_t cycles)
{
    if (!perf || !perf->dwt_enabled) return;
    increment_saturating(&perf->queue_latency_count);
    record_min_max(&perf->queue_latency_min_cycles,
                   &perf->queue_latency_max_cycles,
                   cycles);
    record_sample(perf, EFW_G431_PERF_QUEUE_LATENCY, cycles);
}

void efw_g431_perf_record_critical(efw_g431_perf_t *perf, uint32_t cycles)
{
    if (!perf || !perf->dwt_enabled) return;
    increment_saturating(&perf->critical_count);
    if (cycles > perf->critical_max_cycles) perf->critical_max_cycles = cycles;
    record_sample(perf, EFW_G431_PERF_CRITICAL_SECTION, cycles);
}

void efw_g431_perf_record_adc(efw_g431_perf_t *perf, uint32_t cycles)
{
    if (!perf || !perf->dwt_enabled) return;
    increment_saturating(&perf->adc_complete_count);
    perf->adc_last_cycles = cycles;
    if (cycles > perf->adc_max_cycles) perf->adc_max_cycles = cycles;
    record_sample(perf, EFW_G431_PERF_ADC, cycles);
}

void efw_g431_perf_record_timer(efw_g431_perf_t *perf, uint32_t cycles)
{
    if (!perf || !perf->dwt_enabled) return;
    increment_saturating(&perf->timer_complete_count);
    perf->timer_last_cycles = cycles;
    if (cycles > perf->timer_max_cycles) perf->timer_max_cycles = cycles;
    record_sample(perf, EFW_G431_PERF_TIMER, cycles);
}

void efw_g431_perf_record_stack_high_water(efw_g431_perf_t *perf,
                                           uint32_t used_bytes,
                                           uint32_t capacity_bytes)
{
    if (!perf) return;
    increment_saturating(&perf->stack_sample_count);
    if (used_bytes > perf->stack_high_water_bytes) {
        perf->stack_high_water_bytes = used_bytes;
    }
    if (capacity_bytes != 0u) perf->stack_capacity_bytes = capacity_bytes;
    record_sample(perf, EFW_G431_PERF_STACK_HIGH_WATER, used_bytes);
}

uint32_t efw_g431_perf_percentile(const efw_g431_perf_t *perf,
                                  efw_g431_perf_metric_t metric,
                                  uint8_t percentile)
{
    uint32_t total;
    uint64_t target;
    uint64_t cumulative = 0u;
    uint32_t index;

    if (!perf || metric >= EFW_G431_PERF_METRIC_COUNT ||
        percentile == 0u || percentile > 100u) {
        return 0u;
    }
    total = perf->sample_count[metric];
    if (total == 0u) return 0u;
    target = ((uint64_t)total * percentile + 99u) / 100u;
    for (index = 0u; index < EFW_G431_PERF_HISTOGRAM_BINS; ++index) {
        cumulative += perf->histogram[metric][index];
        if (cumulative >= target) return histogram_upper_bound(index);
    }
    return UINT32_MAX;
}
