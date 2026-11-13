#ifndef EFW_G431_CMD_DEMO_TARGET_WATCHDOG_TEST_H
#define EFW_G431_CMD_DEMO_TARGET_WATCHDOG_TEST_H

#include "efw/core/scheduler.h"

#include <stdint.h>

#ifdef EFW_G431_WATCHDOG_TEST

#define TARGET_WATCHDOG_TEST_TRIGGER_MAGIC 0x57444754u

/* SWD writes this symbol to arm the intentionally non-returning task. */
extern volatile uint32_t g_watchdog_test_trigger;

const efw_scheduler_task_descriptor_t *target_watchdog_test_task(void);

#endif /* EFW_G431_WATCHDOG_TEST */

#endif /* EFW_G431_CMD_DEMO_TARGET_WATCHDOG_TEST_H */
