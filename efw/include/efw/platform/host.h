#ifndef EFW_PLATFORM_HOST_H
#define EFW_PLATFORM_HOST_H

#include "efw/platform/platform.h"

/** @brief Install the deterministic Host platform backend and reset its state. */
efw_status_t efw_platform_host_init(void);

/** @brief Set the Host backend's millisecond and microsecond clocks. */
void efw_platform_host_set_time(uint32_t time_ms, uint32_t time_us);

/** @brief Advance the Host backend's clocks with uint32_t wraparound. */
void efw_platform_host_advance_time(uint32_t delta_ms, uint32_t delta_us);

/** @brief Set the simulated free-running cycle counter. */
void efw_platform_host_set_cycle_counter(uint32_t cycles);

/** @brief Advance the simulated cycle counter with uint32_t wraparound. */
void efw_platform_host_advance_cycle_counter(uint32_t cycles);

/** @brief Set the Host backend's simulated ISR context. */
void efw_platform_host_set_isr(bool in_isr);

/** @brief Return the Host backend's current critical-section nesting depth. */
uint32_t efw_platform_host_critical_depth(void);

/** @brief Return the number of Host memory-barrier hook calls. */
uint32_t efw_platform_host_barrier_count(void);

#endif
