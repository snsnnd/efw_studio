#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/scheduler.h"
#include "efw/platform/host.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t task_runs;

static uint32_t host_scheduler_time_ms(void *user)
{
    EFW_UNUSED(user);
    return efw_platform_time_ms();
}

static uint32_t host_scheduler_time_us(void *user)
{
    EFW_UNUSED(user);
    return efw_platform_time_us();
}

static efw_status_t measured_task(void *ctx)
{
    uint32_t cycles = *(const uint32_t *)ctx;

    ++task_runs;
    efw_platform_host_advance_cycle_counter(cycles);
    return EFW_OK;
}

static efw_status_t configure_runtime(void)
{
    efw_status_t status;

    status = efw_init();
    if (status != EFW_OK) return status;
    status = efw_platform_host_init();
    if (status != EFW_OK) return status;
    return efw_scheduler_set_time_providers(host_scheduler_time_ms,
                                             host_scheduler_time_us,
                                             0);
}

int main(void)
{
    static const uint32_t steady_runtime_cycles = 100u;
    static const efw_scheduler_task_def_t soak_task = {
        "scheduler_soak_task", 10u, measured_task,
        (void *)&steady_runtime_cycles, 0u, 0u,
        EFW_MODULE_CRITICALITY_NORMAL,
        EFW_MODULE_OVERRUN_RECORD,
        EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
    };
    static const efw_scheduler_task_def_t delayed_task = {
        "scheduler_delayed_task", 10u, measured_task,
        (void *)&steady_runtime_cycles, 5u, 50u,
        EFW_MODULE_CRITICALITY_NORMAL,
        EFW_MODULE_OVERRUN_RECORD,
        EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
    };
    const efw_scheduler_slot_t *slot;

    CHECK(configure_runtime() == EFW_OK);
    task_runs = 0u;
    efw_platform_host_set_time(0u, 0u);
    efw_platform_host_set_cycle_counter(0u);
    CHECK(efw_scheduler_register(&soak_task) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);

    for (uint32_t i = 1u; i <= 10000u; ++i) {
        efw_platform_host_set_time(i * 10u, 0u);
        CHECK(efw_scheduler_tick(0u) == EFW_OK);
    }

    CHECK(efw_scheduler_get(soak_task.name, &slot) == EFW_OK);
    CHECK(task_runs == 10000u);
    CHECK(slot->run_count == 10000u);
    CHECK(slot->missed_releases == 0u);
    CHECK(slot->last_start_lateness_ms == 0u);
    CHECK(slot->max_start_lateness_ms == 0u);
    CHECK(slot->last_jitter_ms == 0u && slot->max_jitter_ms == 0u);
    CHECK(slot->last_runtime_cycles == steady_runtime_cycles);
    CHECK(slot->max_runtime_cycles == steady_runtime_cycles);
    CHECK(slot->last_runtime_us == steady_runtime_cycles);
    CHECK(slot->max_runtime_us == steady_runtime_cycles);

    CHECK(configure_runtime() == EFW_OK);
    task_runs = 0u;
    efw_platform_host_set_time(UINT32_MAX - 5u, 0u);
    efw_platform_host_set_cycle_counter(UINT32_MAX - 20u);
    CHECK(efw_scheduler_register(&soak_task) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    efw_platform_host_set_time(4u, 0u);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    efw_platform_host_set_time(14u, 0u);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(efw_scheduler_get(soak_task.name, &slot) == EFW_OK);
    CHECK(task_runs == 2u && slot->missed_releases == 0u);
    CHECK(slot->last_runtime_cycles == steady_runtime_cycles);
    CHECK(slot->max_runtime_cycles == steady_runtime_cycles);

    CHECK(configure_runtime() == EFW_OK);
    task_runs = 0u;
    efw_platform_host_set_time(0u, 0u);
    efw_platform_host_set_cycle_counter(0u);
    CHECK(efw_scheduler_register(&delayed_task) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    efw_platform_host_set_time(10u, 0u);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    efw_platform_host_set_time(35u, 0u);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(efw_scheduler_get(delayed_task.name, &slot) == EFW_OK);
    CHECK(task_runs == 2u);
    CHECK(slot->missed_releases == 1u);
    CHECK(slot->last_start_lateness_ms == 15u);
    CHECK(slot->last_jitter_ms == 15u && slot->max_jitter_ms == 15u);
    CHECK(slot->overrun_count == 2u);
    CHECK(slot->deadline_miss_count == 1u);
    CHECK(slot->last_deadline_lateness_ms == 11u);
    CHECK(slot->max_deadline_lateness_ms == 11u);
    efw_platform_host_set_time(40u, 0u);
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(efw_scheduler_get(delayed_task.name, &slot) == EFW_OK);
    CHECK(task_runs == 3u && slot->last_start_lateness_ms == 0u);
    CHECK(slot->last_jitter_ms == 15u && slot->max_jitter_ms == 15u);

    return 0;
}
