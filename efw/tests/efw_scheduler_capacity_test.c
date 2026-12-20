#include "efw/core/config.h"
#include "efw/core/scheduler.h"
#include "efw/platform/host.h"
#include "efw_test_init.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t fake_time_ms;

static uint32_t fake_time(void *user)
{
    (void)user;
    return fake_time_ms;
}

static efw_status_t noop_task(void *ctx)
{
    (void)ctx;
    return EFW_OK;
}

int main(void)
{
    static efw_scheduler_task_descriptor_t tasks[EFW_MAX_SCHEDULER_TASKS + 1u];
    static char names[EFW_MAX_SCHEDULER_TASKS + 1u][24];
    const efw_scheduler_slot_t *slot;

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_scheduler_set_time_providers(fake_time, 0, 0) == EFW_OK);

    for (size_t i = 0u; i < EFW_MAX_SCHEDULER_TASKS + 1u; ++i) {
        names[i][0] = 'c';
        names[i][1] = 'a';
        names[i][2] = 'p';
        names[i][3] = '-';
        names[i][4] = (char)('0' + (i / 10u));
        names[i][5] = (char)('0' + (i % 10u));
        names[i][6] = '\0';
        tasks[i].name = names[i];
        tasks[i].fn = noop_task;
        tasks[i].ctx = 0;
        tasks[i].config.period_ms = 1u;
        tasks[i].config.deadline_ms = 0u;
        tasks[i].config.budget_us = 0u;
        tasks[i].config.criticality = EFW_SCHEDULER_CRITICALITY_BEST_EFFORT;
        tasks[i].config.overrun_policy = EFW_SCHEDULER_OVERRUN_RECORD;
        tasks[i].config.callback_failure_policy =
            EFW_SCHEDULER_CALLBACK_FAILURE_FAIL_TICK;
        CHECK(efw_scheduler_register_descriptor(&tasks[i]) ==
              (i < EFW_MAX_SCHEDULER_TASKS ? EFW_OK : EFW_ERR_FULL));
    }
    CHECK(efw_scheduler_task_count() == EFW_MAX_SCHEDULER_TASKS);
    CHECK(efw_scheduler_get(names[EFW_MAX_SCHEDULER_TASKS], &slot) == EFW_ERR_NOT_FOUND);
    return 0;
}
