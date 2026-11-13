#ifndef EFW_G431_CMD_DEMO_TARGET_PERF_H
#define EFW_G431_CMD_DEMO_TARGET_PERF_H

#include <stdint.h>

#define EFW_G431_PERF_HISTOGRAM_BINS 32u

/** @brief Bounded sample streams collected by the target instrumentation. */
typedef enum {
    EFW_G431_PERF_COMMAND = 0,
    EFW_G431_PERF_RX_IRQ,
    EFW_G431_PERF_RX_IRQ_LATENCY,
    EFW_G431_PERF_QUEUE_LATENCY,
    EFW_G431_PERF_CRITICAL_SECTION,
    EFW_G431_PERF_ADC,
    EFW_G431_PERF_TIMER,
    EFW_G431_PERF_STACK_HIGH_WATER,
    EFW_G431_PERF_METRIC_COUNT
} efw_g431_perf_metric_t;

/**
 * @brief Bounded target-side measurements exposed by the perf command.
 *
 * These counters are observations, not timing guarantees. In particular,
 * command and interrupt measurements include the instrumentation boundary.
 */
typedef struct {
    uint8_t dwt_enabled;
    uint32_t core_hz;

    volatile uint32_t command_count;
    volatile uint32_t command_min_cycles;
    volatile uint32_t command_max_cycles;

    volatile uint32_t rx_irq_count;
    volatile uint32_t rx_irq_min_cycles;
    volatile uint32_t rx_irq_max_cycles;
    volatile uint32_t rx_irq_latency_count;
    volatile uint32_t rx_irq_latency_min_cycles;
    volatile uint32_t rx_irq_latency_max_cycles;
    volatile uint32_t rx_overflow_count;
    volatile uint32_t rx_error_count;

    volatile uint32_t critical_count;
    volatile uint32_t critical_max_cycles;

    volatile uint32_t queue_latency_count;
    volatile uint32_t queue_latency_min_cycles;
    volatile uint32_t queue_latency_max_cycles;

    volatile uint32_t adc_complete_count;
    volatile uint32_t adc_error_count;
    volatile uint32_t adc_last_cycles;
    volatile uint32_t adc_max_cycles;

    volatile uint32_t timer_complete_count;
    volatile uint32_t timer_error_count;
    volatile uint32_t timer_last_cycles;
    volatile uint32_t timer_max_cycles;

    volatile uint32_t stack_sample_count;
    volatile uint32_t stack_high_water_bytes;
    volatile uint32_t stack_capacity_bytes;

    /**
     * Per-metric logarithmic histograms. Recording is O(1); percentile lookup
     * is bounded and intended for the command/maintenance path, not an ISR.
     */
    volatile uint32_t sample_count[EFW_G431_PERF_METRIC_COUNT];
    volatile uint32_t histogram[EFW_G431_PERF_METRIC_COUNT]
                               [EFW_G431_PERF_HISTOGRAM_BINS];
} efw_g431_perf_t;

void efw_g431_perf_init(efw_g431_perf_t *perf);
uint32_t efw_g431_cycles(void);

void efw_g431_perf_record_command(efw_g431_perf_t *perf, uint32_t cycles);
void efw_g431_perf_record_rx_irq(efw_g431_perf_t *perf, uint32_t cycles);
void efw_g431_perf_record_rx_irq_latency(efw_g431_perf_t *perf,
                                         uint32_t cycles);
void efw_g431_perf_record_queue_latency(efw_g431_perf_t *perf,
                                        uint32_t cycles);
void efw_g431_perf_record_critical(efw_g431_perf_t *perf, uint32_t cycles);
void efw_g431_perf_record_adc(efw_g431_perf_t *perf, uint32_t cycles);
void efw_g431_perf_record_timer(efw_g431_perf_t *perf, uint32_t cycles);

/**
 * @brief Record a target-owned stack depth/high-water observation in bytes.
 *
 * The caller supplies a bounded observation or scan result; this API does not
 * assume a linker symbol, stack direction, or fill pattern. It may be called
 * from a low-priority maintenance path or a bounded instrumentation point, never
 * as part of a hard interrupt fast path unless the caller accepts that cost.
 */
void efw_g431_perf_record_stack_high_water(efw_g431_perf_t *perf,
                                           uint32_t used_bytes,
                                           uint32_t capacity_bytes);

/**
 * @brief Return a conservative logarithmic-histogram percentile upper bound.
 *
 * `percentile` accepts 1..100. A result of zero means no samples or invalid
 * input. Values are bucket upper bounds, not exact order statistics.
 */
uint32_t efw_g431_perf_percentile(const efw_g431_perf_t *perf,
                                  efw_g431_perf_metric_t metric,
                                  uint8_t percentile);

#endif /* EFW_G431_CMD_DEMO_TARGET_PERF_H */
