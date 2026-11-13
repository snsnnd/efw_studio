#ifndef EFW_G431_CMD_DEMO_TARGET_WATCHDOG_H
#define EFW_G431_CMD_DEMO_TARGET_WATCHDOG_H

#include "efw/core/scheduler.h"

#include <stdint.h>

efw_status_t target_watchdog_init(void);
efw_status_t target_watchdog_start(void);
void target_watchdog_feed(void);
efw_status_t target_watchdog_trip(void);

void target_watchdog_scheduler_fault(const efw_scheduler_fault_event_t *event,
                                     void *user);

uint32_t target_watchdog_reset_flags(void);
uint32_t target_watchdog_history_count(void);
uint32_t target_watchdog_feed_count(void);
uint32_t target_watchdog_last_fault_flags(void);
int32_t target_watchdog_last_fault_status(void);
uint32_t target_watchdog_last_task_hash(void);
uint8_t target_watchdog_is_active(void);

#endif /* EFW_G431_CMD_DEMO_TARGET_WATCHDOG_H */
