#ifndef EFW_G431_CMD_DEMO_TARGET_LITETUNE_H
#define EFW_G431_CMD_DEMO_TARGET_LITETUNE_H

#include "efw/core/common.h"

#include <stdint.h>

#ifdef EFW_G431_LITETUNE

/** Initialise the target-owned LiteTune transport while EFW is configuring. */
efw_status_t target_litetune_init(void);

/** Run the bounded, non-ISR LiteTune service and safe-cycle commit. */
void target_litetune_process(void);

/** Forward one received UART byte from the UART ISR. */
void target_litetune_rx_byte(uint8_t byte);

/** Forward completion/error of the target-owned asynchronous UART TX. */
void target_litetune_tx_complete(void);
void target_litetune_tx_error(void);

/** Bounded transport diagnostics for SWD/UART evidence. */
uint32_t target_litetune_tx_error_count(void);
uint32_t target_litetune_rx_error_count(void);

#endif /* EFW_G431_LITETUNE */

#endif /* EFW_G431_CMD_DEMO_TARGET_LITETUNE_H */
