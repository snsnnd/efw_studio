#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/scheduler.h"
#include "efw/platform/host.h"

#include <stdint.h>

static uint32_t fake_time_ms;
static uint32_t fake_time_us;
static uint32_t budget_task_increment_us = 200u;
static uint32_t task_runs;
static uint32_t descriptor_lifetime_runs;
static uint32_t event_value;
static int test_failed;
static uint32_t scheduler_fault_calls;
static uint8_t scheduler_fault_flags;
static efw_status_t scheduler_fault_status;
static const char *scheduler_fault_name;
static efw_status_t scheduler_fault_reentrant_status;

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t fake_time(void *user)
{
    (void)user;
    return fake_time_ms;
}

static uint32_t fake_time_microseconds(void *user)
{
    (void)user;
    return fake_time_us;
}

static efw_status_t budget_task(void *ctx)
{
    uint32_t *runs = (uint32_t *)ctx;
    ++(*runs);
    fake_time_us += budget_task_increment_us;
    return EFW_OK;
}

static efw_status_t count_task(void *ctx)
{
    uint32_t *runs = (uint32_t *)ctx;
    ++(*runs);
    return EFW_OK;
}

static efw_status_t stack_descriptor_callback(void *ctx)
{
    uint32_t *runs = (uint32_t *)ctx;
    ++(*runs);
    return EFW_OK;
}

static efw_status_t register_stack_descriptor(void)
{
    efw_scheduler_task_descriptor_t descriptor = {
        .name = "stack_descriptor_task",
        .fn = stack_descriptor_callback,
        .ctx = &descriptor_lifetime_runs,
        .config = {
            .period_ms = 7u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };

    return efw_scheduler_register_descriptor(&descriptor);
}

static efw_status_t failing_task(void *ctx)
{
    uint32_t *runs = (uint32_t *)ctx;
    ++(*runs);
    return EFW_ERR_IO;
}

static void capture_scheduler_fault(const efw_scheduler_fault_event_t *event,
                                    void *user)
{
    (void)user;
    ++scheduler_fault_calls;
    scheduler_fault_flags = event->flags;
    scheduler_fault_status = event->status;
    scheduler_fault_name = event->slot->def.name;
    scheduler_fault_reentrant_status =
        efw_scheduler_set_fault_handler(NULL, NULL);
}

static void consume_event(uint16_t topic_id, const void *data, uint16_t size, void *user)
{
    (void)topic_id;
    (void)user;
    if (size != sizeof(event_value)) {
        test_failed = 1;
        return;
    }
    event_value = *(const uint32_t *)data;
}

int main(void)
{
    static const efw_scheduler_task_descriptor_t task = {
        .name = "smoke_task",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t fallback_task = {
        .name = "fallback_task",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t budgeted_task = {
        .name = "budgeted_task",
        .fn = budget_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 5u,
            .budget_us = 100u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t skip_task = {
        .name = "skip_task",
        .fn = budget_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 100u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_SKIP_NEXT,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t fail_task = {
        .name = "fail_task",
        .fn = budget_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 100u,
            .criticality = EFW_MODULE_CRITICALITY_SAFETY,
            .overrun_policy = EFW_MODULE_OVERRUN_FAIL_TICK,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t record_failure_task = {
        .name = "record_failure_task",
        .fn = failing_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_RECORD
        }
    };
    static const efw_scheduler_task_descriptor_t pause_failure_task = {
        .name = "pause_failure_task",
        .fn = failing_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_PAUSE_TASK
        }
    };
    static const efw_scheduler_task_descriptor_t safety_escalation_task = {
        .name = "safety_escalation_task",
        .fn = budget_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 100u,
            .criticality = EFW_MODULE_CRITICALITY_SAFETY,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_RECORD
        }
    };
    static const efw_scheduler_task_descriptor_t deadline_only_task = {
        .name = "deadline_only_task",
        .fn = budget_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 5u,
            .budget_us = 1000u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_RECORD
        }
    };
    static const efw_scheduler_task_descriptor_t canonical_task = {
        .name = "canonical_task",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 10u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    static const efw_scheduler_task_descriptor_t canonical_at_task = {
        .name = "canonical_at_task",
        .fn = count_task,
        .ctx = &task_runs,
        .config = {
            .period_ms = 20u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_BEST_EFFORT,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    const efw_scheduler_slot_t *budgeted_slot;
    const efw_scheduler_slot_t *descriptor_slot;
    uint32_t posted_value = 42u;

    CHECK(efw_lifecycle_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_CONFIGURING) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&fallback_task) == EFW_OK);
    CHECK(efw_scheduler_task_count() == 1u);

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&canonical_task) == EFW_OK);
    CHECK(efw_scheduler_get("canonical_task", &descriptor_slot) == EFW_OK);
    CHECK(descriptor_slot->def.config.period_ms == canonical_task.config.period_ms);
    CHECK(descriptor_slot->def.fn == canonical_task.fn);
    CHECK(descriptor_slot->def.ctx == canonical_task.ctx);
    CHECK(efw_scheduler_register_descriptor_at(&canonical_at_task, 123u) == EFW_OK);
    CHECK(efw_scheduler_get("canonical_at_task", &descriptor_slot) == EFW_OK);
    CHECK(descriptor_slot->next_release_ms == 123u);
    descriptor_lifetime_runs = 0u;
    CHECK(register_stack_descriptor() == EFW_OK);
    CHECK(efw_scheduler_get("stack_descriptor_task", &descriptor_slot) == EFW_OK);
    CHECK(descriptor_slot->def.fn == stack_descriptor_callback);
    CHECK(descriptor_slot->def.ctx == &descriptor_lifetime_runs);
    CHECK(efw_scheduler_tick(7u) == EFW_OK);
    CHECK(descriptor_lifetime_runs == 1u);
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&fallback_task) == EFW_OK);
    CHECK(efw_scheduler_tick(9u) == EFW_OK);
    CHECK(task_runs == 0u);
    CHECK(efw_scheduler_tick(1u) == EFW_OK);
    CHECK(task_runs == 1u);
    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    CHECK(efw_scheduler_set_time_providers(fake_time, NULL, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&task) == EFW_OK);

    fake_time_ms = 9u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 0u);
    fake_time_ms = 10u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 1u);

    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    fake_time_ms = 0u;
    fake_time_us = 0u;
    CHECK(efw_scheduler_set_time_providers(fake_time, fake_time_microseconds, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&budgeted_task) == EFW_OK);
    fake_time_ms = 15u;
    fake_time_us = 15000u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(efw_scheduler_get("budgeted_task", &budgeted_slot) == EFW_OK);
    CHECK(task_runs == 1u);
    CHECK(budgeted_slot->overrun_count == 1u);
    CHECK(budgeted_slot->deadline_miss_count == 1u);
    CHECK(budgeted_slot->last_deadline_lateness_ms == 1u);

    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    fake_time_ms = 0u;
    fake_time_us = 0u;
    budget_task_increment_us = 100u;
    CHECK(efw_scheduler_set_time_providers(fake_time, fake_time_microseconds, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&budgeted_task) == EFW_OK);
    fake_time_ms = 10u;
    fake_time_us = 10000u - budget_task_increment_us;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(efw_scheduler_get("budgeted_task", &budgeted_slot) == EFW_OK);
    CHECK(budgeted_slot->overrun_count == 0u);
    CHECK(budgeted_slot->deadline_miss_count == 0u);
    budget_task_increment_us = 200u;

    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    fake_time_ms = 0u;
    fake_time_us = 0u;
    CHECK(efw_scheduler_set_time_providers(fake_time, fake_time_microseconds, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&skip_task) == EFW_OK);
    fake_time_ms = 10u;
    fake_time_us = 10000u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(efw_scheduler_get("skip_task", &budgeted_slot) == EFW_OK);
    CHECK(budgeted_slot->next_release_ms == 30u);

    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    fake_time_ms = 0u;
    fake_time_us = 0u;
    CHECK(efw_scheduler_set_time_providers(fake_time, fake_time_microseconds, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&fail_task) == EFW_OK);
    fake_time_ms = 10u;
    fake_time_us = 10000u;
    CHECK(efw_scheduler_tick(0u) == EFW_ERR_DEADLINE);
    CHECK(task_runs == 1u);

    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    fake_time_ms = 0u;
    fake_time_us = 0u;
    CHECK(efw_scheduler_set_time_providers(fake_time, fake_time_microseconds, NULL) == EFW_OK);
    scheduler_fault_calls = 0u;
    scheduler_fault_flags = 0u;
    scheduler_fault_status = EFW_OK;
    scheduler_fault_name = NULL;
    scheduler_fault_reentrant_status = EFW_OK;
    CHECK(efw_scheduler_set_fault_handler(capture_scheduler_fault, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&record_failure_task) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&pause_failure_task) == EFW_OK);
    fake_time_ms = 10u;
    fake_time_us = 10000u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(efw_scheduler_get("record_failure_task", &budgeted_slot) == EFW_OK);
    CHECK(budgeted_slot->callback_failure_count == 1u);
    CHECK(budgeted_slot->last_callback_status == EFW_ERR_IO);
    CHECK(budgeted_slot->active == 1u);
    CHECK(efw_scheduler_get("pause_failure_task", &budgeted_slot) == EFW_OK);
    CHECK(budgeted_slot->callback_failure_count == 1u);
    CHECK(budgeted_slot->active == 0u);
    CHECK(task_runs == 2u);
    CHECK(scheduler_fault_calls == 2u);
    CHECK(scheduler_fault_flags == EFW_SCHEDULER_FAULT_CALLBACK_FAILURE);
    CHECK(scheduler_fault_status == EFW_ERR_IO);
    CHECK(scheduler_fault_reentrant_status == EFW_ERR_NOT_READY);
    fake_time_ms = 20u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(task_runs == 3u);

    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    fake_time_ms = 0u;
    fake_time_us = 0u;
    CHECK(efw_scheduler_set_time_providers(fake_time, fake_time_microseconds, NULL) == EFW_OK);
    scheduler_fault_calls = 0u;
    scheduler_fault_flags = 0u;
    scheduler_fault_status = EFW_OK;
    scheduler_fault_name = NULL;
    scheduler_fault_reentrant_status = EFW_OK;
    CHECK(efw_scheduler_set_fault_handler(capture_scheduler_fault, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&deadline_only_task) == EFW_OK);
    fake_time_ms = 16u;
    fake_time_us = 16000u;
    CHECK(efw_scheduler_tick(0u) == EFW_OK);
    CHECK(scheduler_fault_calls == 1u);
    CHECK(scheduler_fault_flags == EFW_SCHEDULER_FAULT_DEADLINE_MISS);
    CHECK(scheduler_fault_status == EFW_ERR_DEADLINE);
    CHECK(scheduler_fault_name == deadline_only_task.name);

    CHECK(efw_init() == EFW_OK);
    task_runs = 0u;
    fake_time_ms = 0u;
    fake_time_us = 0u;
    CHECK(efw_scheduler_set_time_providers(fake_time, fake_time_microseconds, NULL) == EFW_OK);
    scheduler_fault_calls = 0u;
    scheduler_fault_flags = 0u;
    scheduler_fault_status = EFW_OK;
    scheduler_fault_name = NULL;
    scheduler_fault_reentrant_status = EFW_OK;
    CHECK(efw_scheduler_set_fault_handler(capture_scheduler_fault, NULL) == EFW_OK);
    CHECK(efw_scheduler_register_descriptor(&safety_escalation_task) == EFW_OK);
    fake_time_ms = 10u;
    fake_time_us = 10000u;
    CHECK(efw_scheduler_tick(0u) == EFW_ERR_DEADLINE);
    CHECK(efw_scheduler_get("safety_escalation_task", &budgeted_slot) == EFW_OK);
    CHECK(budgeted_slot->escalation_count == 1u);
    CHECK(scheduler_fault_calls == 1u);
    CHECK(scheduler_fault_flags == (EFW_SCHEDULER_FAULT_BUDGET_OVERRUN |
                                    EFW_SCHEDULER_FAULT_SAFETY_ESCALATION));
    CHECK(scheduler_fault_status == EFW_ERR_DEADLINE);
    CHECK(scheduler_fault_name == safety_escalation_task.name);
    CHECK(scheduler_fault_reentrant_status == EFW_ERR_NOT_READY);

    CHECK(efw_topic_subscribe(7u, consume_event, NULL) == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_event_queue_post(7u, &posted_value, sizeof(posted_value)) == EFW_OK);
    CHECK(efw_event_queue_process() == EFW_OK);
    CHECK(!test_failed);
    CHECK(event_value == posted_value);

    return 0;
}
