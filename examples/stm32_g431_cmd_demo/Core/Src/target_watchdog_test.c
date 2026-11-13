#include "target_watchdog_test.h"

#ifdef EFW_G431_WATCHDOG_TEST

#include "main.h"

__attribute__((used)) volatile uint32_t g_watchdog_test_trigger;

static efw_status_t target_watchdog_test_task_fn(void *ctx)
{
    EFW_UNUSED(ctx);
    if (g_watchdog_test_trigger != TARGET_WATCHDOG_TEST_TRIGGER_MAGIC) {
        return EFW_OK;
    }

    /* This loop is intentional and exists only in the watchdog test image.
     * The independent IWDG is the bounded termination mechanism. */
    __disable_irq();
    for (;;) {
        __NOP();
    }
}

static const efw_scheduler_task_descriptor_t g_watchdog_test_task = {
    .name = "test.watchdog.nonreturn",
    .fn = target_watchdog_test_task_fn,
    .ctx = 0,
    .config = {
        .period_ms = 1u,
        .deadline_ms = 1u,
        .budget_us = 0u,
        .criticality = EFW_SCHEDULER_CRITICALITY_SAFETY,
        .overrun_policy = EFW_SCHEDULER_OVERRUN_FAIL_TICK,
        .callback_failure_policy = EFW_SCHEDULER_CALLBACK_FAILURE_FAIL_TICK
    }
};

const efw_scheduler_task_descriptor_t *target_watchdog_test_task(void)
{
    return &g_watchdog_test_task;
}

#endif /* EFW_G431_WATCHDOG_TEST */
