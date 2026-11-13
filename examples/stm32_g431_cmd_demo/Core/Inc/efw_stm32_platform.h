#ifndef EFW_G431_CMD_DEMO_PLATFORM_H
#define EFW_G431_CMD_DEMO_PLATFORM_H

#include "efw/core/common.h"
#include "target_perf.h"

typedef struct {
    uint32_t count;
    int32_t last_status;
    uint32_t tim6_cr1;
    uint32_t adc1_cr;
    uint32_t dma1_ch1_ccr;
    uint32_t tim6_irq_enabled;
    uint32_t dma1_ch1_irq_enabled;
} efw_g431_safe_state_snapshot_t;

/* Exported for SWD readback and the target perf command.  The values are
 * captured after each platform safe-state action, including repeated calls. */
extern volatile efw_g431_safe_state_snapshot_t g_efw_g431_safe_state;

/** @brief Install the STM32 platform services used by the EFW core. */
efw_status_t efw_platform_stm32_init(void);

/** @brief Bind optional target measurements before platform initialization. */
void efw_platform_stm32_bind_perf(efw_g431_perf_t *perf);

#endif /* EFW_G431_CMD_DEMO_PLATFORM_H */
