#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/scheduler.h"
#include "efw/platform/host.h"

#include <string.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static char sequence[3];
static uint32_t sequence_count;
static uint32_t clock_ms;
static uint32_t trace_begin_count;
static uint32_t trace_end_count;
static uint32_t last_duration_ms;
static uint32_t host_tick_count;
static uint32_t descriptor_task_runs;
static uint32_t topic_callback_runs;
static uint32_t topic_callback_value;

static void generated_init(void)
{
    sequence[sequence_count++] = 'I';
    clock_ms += 3u;
}

static void generated_tick(void)
{
    sequence[sequence_count++] = 'T';
    clock_ms += 2u;
}

static uint32_t time_provider(void *user)
{
    return *(uint32_t *)user;
}

static uint32_t host_time_ms(void *user)
{
    EFW_UNUSED(user);
    return efw_platform_time_ms();
}

static uint32_t host_time_us(void *user)
{
    EFW_UNUSED(user);
    return efw_platform_time_us();
}

static void host_generated_tick(void)
{
    ++host_tick_count;
}

static efw_status_t generated_descriptor_task(void *ctx)
{
    (void)ctx;
    ++descriptor_task_runs;
    return EFW_OK;
}

#if EFW_ENABLE_SCHEDULER
static efw_status_t register_ephemeral_generated_manifest(
    const efw_app_generated_runtime_t *runtime)
{
    efw_scheduler_task_descriptor_t task = {
        .name = "ephemeral_generated_task",
        .fn = generated_descriptor_task,
        .ctx = 0,
        .config = {
            .period_ms = 2u,
            .deadline_ms = 0u,
            .budget_us = 0u,
            .criticality = EFW_MODULE_CRITICALITY_NORMAL,
            .overrun_policy = EFW_MODULE_OVERRUN_RECORD,
            .callback_failure_policy = EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
        }
    };
    const efw_app_generated_manifest_t manifest = {
        .scheduler_tasks = &task,
        .scheduler_task_count = 1u,
        .topics = 0,
        .topic_count = 0u
    };

    /* The registration helper copies the descriptor/config; only the
     * runtime and task callback/name contract extends past this return. */
    {
        efw_status_t status =
            efw_app_generated_register_scheduler_tasks(runtime, &manifest);
        task.name = "reused_descriptor_storage";
        task.fn = 0;
        task.ctx = &status;
        task.config.period_ms = 99u;
        return status;
    }
}
#endif

static void generated_topic_callback(uint16_t topic_id,
                                     const void *data,
                                     uint16_t size,
                                     void *user)
{
    (void)user;
    if (topic_id == 42u && data && size == sizeof(topic_callback_value)) {
        topic_callback_value = *(const uint32_t *)data;
        ++topic_callback_runs;
    }
}

static void trace_callback(const char *event,
                           const char *name,
                           efw_status_t status,
                           uint32_t now_ms,
                           uint32_t duration_ms,
                           void *user)
{
    (void)now_ms;
    (void)user;
    if (strcmp(name, "generated.init") == 0 || strcmp(name, "generated.tick") == 0) {
        if (status != EFW_OK) return;
        if (strcmp(event, "app.step.begin") == 0) {
            ++trace_begin_count;
        } else if (strcmp(event, "app.step.end") == 0) {
            ++trace_end_count;
            last_duration_ms = duration_ms;
        }
    }
}

int main(void)
{
    static const efw_app_generated_runtime_t runtime = {
        generated_init,
        generated_tick
    };
    static const efw_app_generated_runtime_t no_tick = {
        generated_init,
        0
    };
#if EFW_ENABLE_SCHEDULER
    static const efw_scheduler_task_descriptor_t descriptor_tasks[] = {
        {
            "generated_descriptor_task",
            generated_descriptor_task,
            0,
            { 2u, 0u, 0u, EFW_MODULE_CRITICALITY_NORMAL,
              EFW_MODULE_OVERRUN_RECORD,
              EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK }
        }
    };
    static const efw_scheduler_task_descriptor_t rollback_tasks[] = {
        {
            "rollback_first",
            generated_descriptor_task,
            0,
            { 2u, 0u, 0u, EFW_MODULE_CRITICALITY_NORMAL,
              EFW_MODULE_OVERRUN_RECORD,
              EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK }
        },
        { 0, generated_descriptor_task, 0, { 2u, 0u, 0u, 0u, 0u, 0u } }
    };
#endif
#if EFW_ENABLE_EVENT
    static const efw_app_generated_topic_descriptor_t topic_descriptors[] = {
        { 42u, "generated_topic", sizeof(uint32_t) }
    };
#endif
    static const efw_app_generated_runtime_t descriptor_runtime = {
        .init = generated_init,
        .tick = generated_tick
    };
    static const efw_app_generated_manifest_t descriptor_manifest = {
#if EFW_ENABLE_SCHEDULER
        .scheduler_tasks = descriptor_tasks,
        .scheduler_task_count = (uint16_t)(sizeof(descriptor_tasks) /
                                           sizeof(descriptor_tasks[0])),
#endif
#if EFW_ENABLE_EVENT
        .topics = topic_descriptors,
        .topic_count = (uint16_t)(sizeof(topic_descriptors) /
                                  sizeof(topic_descriptors[0]))
#else
        .topics = 0,
        .topic_count = 0u
#endif
    };
#if EFW_ENABLE_SCHEDULER
    static const efw_app_generated_runtime_t rollback_runtime = {
        .init = 0,
        .tick = 0
    };
    static const efw_app_generated_manifest_t rollback_manifest = {
        .scheduler_tasks = rollback_tasks,
        .scheduler_task_count = (uint16_t)(sizeof(rollback_tasks) /
                                           sizeof(rollback_tasks[0])),
        .topics = 0,
        .topic_count = 0u
    };
#endif

    CHECK(efw_app_generated_init(0) == EFW_ERR_INVALID);
    CHECK(efw_app_generated_init(&runtime) == EFW_ERR_NOT_READY);
    CHECK(efw_app_generated_tick(&no_tick) == EFW_ERR_INVALID);
    CHECK(efw_init() == EFW_OK);

    efw_app_set_time_provider(time_provider, &clock_ms);
    efw_app_set_trace_callback(trace_callback, 0);
    clock_ms = 10u;

    CHECK(efw_app_generated_init(&runtime) == EFW_OK);
    CHECK(efw_app_generated_tick(&runtime) == EFW_OK);
    CHECK(sequence_count == 2u);
    CHECK(sequence[0] == 'I' && sequence[1] == 'T');
    CHECK(trace_begin_count == 2u);
    CHECK(trace_end_count == 2u);
    CHECK(last_duration_ms == 2u);

#if EFW_ENABLE_SCHEDULER
    {
        descriptor_task_runs = 0u;
        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_host_init() == EFW_OK);
        CHECK(efw_app_generated_register_scheduler_tasks(&rollback_runtime,
                                                         &rollback_manifest) ==
              EFW_ERR_RANGE);
        CHECK(efw_scheduler_task_count() == 0u);
        CHECK(register_ephemeral_generated_manifest(&descriptor_runtime) == EFW_OK);
        CHECK(efw_scheduler_task_count() == 1u);
        {
            const efw_scheduler_slot_t *slot;
            CHECK(efw_scheduler_get("ephemeral_generated_task", &slot) == EFW_OK);
            CHECK(slot->def.period_ms == 2u);
            CHECK(slot->def.fn == generated_descriptor_task);
            CHECK(slot->def.ctx == 0);
        }
        CHECK(efw_app_generated_register_scheduler_tasks(&descriptor_runtime,
                                                         &descriptor_manifest) ==
              EFW_ERR_ALREADY_EXISTS);
        CHECK(efw_app_generated_tick(&descriptor_runtime) == EFW_ERR_BUSY);
        CHECK(efw_scheduler_unregister("ephemeral_generated_task") == EFW_OK);
        CHECK(efw_scheduler_task_count() == 0u);
        CHECK(efw_app_generated_tick(&descriptor_runtime) == EFW_OK);
        CHECK(efw_app_generated_register_scheduler_tasks(&descriptor_runtime,
                                                         &descriptor_manifest) ==
              EFW_OK);
        CHECK(efw_app_generated_register_scheduler_tasks(&descriptor_runtime,
                                                         &descriptor_manifest) ==
              EFW_ERR_ALREADY_EXISTS);
        CHECK(efw_app_generated_tick(&descriptor_runtime) == EFW_ERR_BUSY);
        CHECK(efw_app_generated_unregister_scheduler_tasks(&descriptor_runtime) ==
              EFW_OK);
        CHECK(efw_scheduler_task_count() == 0u);
        CHECK(efw_app_generated_unregister_scheduler_tasks(&descriptor_runtime) ==
              EFW_ERR_NOT_FOUND);

        CHECK(efw_app_generated_register_scheduler_tasks(&descriptor_runtime,
                                                         &descriptor_manifest) ==
              EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
        CHECK(efw_scheduler_tick(2u) == EFW_OK);
        CHECK(descriptor_task_runs == 1u);
        CHECK(efw_app_generated_tick(&descriptor_runtime) == EFW_ERR_BUSY);
    }
#endif

#if EFW_ENABLE_EVENT
    {
        uint32_t value = 0x12345678u;

        topic_callback_runs = 0u;
        topic_callback_value = 0u;
        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_host_init() == EFW_OK);
        CHECK(efw_topic_subscribe(42u, generated_topic_callback, 0) == EFW_OK);
        CHECK(efw_app_generated_topic_publish(&descriptor_manifest, 1u,
                                              &value, sizeof(value)) ==
              EFW_ERR_INVALID);
        CHECK(efw_app_generated_topic_publish(&descriptor_manifest, 0u,
                                              &value, sizeof(uint16_t)) ==
              EFW_ERR_RANGE);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
        CHECK(efw_app_generated_topic_publish(&descriptor_manifest, 0u,
                                              &value, sizeof(value)) == EFW_OK);
        CHECK(topic_callback_runs == 1u && topic_callback_value == value);
    }
#endif

#if EFW_ENABLE_SCHEDULER
    {
        efw_scheduler_handle_t scheduler_handle;
        efw_scheduler_handle_t duplicate_handle;
        const efw_scheduler_slot_t *scheduler_slot;

        CHECK(efw_init() == EFW_OK);
        CHECK(efw_app_generated_register_scheduler_task(0, "generated_task", 5u,
                                                        &scheduler_handle) == EFW_ERR_INVALID);
        CHECK(efw_app_generated_register_scheduler_task(&runtime, 0, 5u,
                                                        &scheduler_handle) == EFW_ERR_INVALID);
        CHECK(efw_app_generated_register_scheduler_task(&runtime, "generated_task", 5u,
                                                        0) == EFW_ERR_INVALID);
        CHECK(efw_app_generated_register_scheduler_task(&runtime, "generated_task", 0u,
                                                        &scheduler_handle) == EFW_ERR_RANGE);
        CHECK(efw_init() == EFW_OK);
        sequence_count = 0u;
        clock_ms = 0u;
        trace_begin_count = 0u;
        trace_end_count = 0u;
        CHECK(efw_app_generated_register_scheduler_task(&runtime, "generated_task", 5u,
                                                         &scheduler_handle) == EFW_OK);
        CHECK(scheduler_handle != 0u);
        CHECK(efw_scheduler_task_count() == 1u);
        CHECK(efw_app_generated_register_scheduler_task(&runtime, "generated_task_2", 5u,
                                                         &duplicate_handle) == EFW_ERR_ALREADY_EXISTS);
        CHECK(duplicate_handle == 0u);
        CHECK(efw_scheduler_task_count() == 1u);
        CHECK(efw_app_generated_tick(&runtime) == EFW_ERR_BUSY);
        CHECK(sequence_count == 0u);
        CHECK(efw_scheduler_get_by_handle(scheduler_handle, &scheduler_slot) == EFW_OK);
        CHECK(strcmp(scheduler_slot->def.name, "generated_task") == 0);
        CHECK(scheduler_slot->def.period_ms == 5u);
        CHECK(scheduler_slot->def.ctx == (void *)&runtime);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
        CHECK(efw_app_generated_register_scheduler_task(&runtime, "late_task", 5u,
                                                        &scheduler_handle) == EFW_ERR_FROZEN);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
        CHECK(efw_scheduler_tick(4u) == EFW_OK);
        CHECK(sequence_count == 0u);
        CHECK(efw_scheduler_tick(1u) == EFW_OK);
        CHECK(sequence_count == 1u && sequence[0] == 'T');
        CHECK(efw_scheduler_tick(5u) == EFW_OK);
        CHECK(sequence_count == 2u && sequence[1] == 'T');
        CHECK(trace_begin_count == 2u);
        CHECK(trace_end_count == 2u);

        {
            efw_scheduler_handle_t stale_handle = scheduler_handle;

            CHECK(efw_init() == EFW_OK);
            sequence_count = 0u;
            CHECK(efw_scheduler_get_by_handle(stale_handle, &scheduler_slot) ==
                  EFW_ERR_INVALID_HANDLE);
            CHECK(efw_app_generated_register_scheduler_task(&runtime,
                                                             "generated_epoch_task",
                                                             5u,
                                                             &scheduler_handle) == EFW_OK);
            CHECK(efw_app_generated_tick(&runtime) == EFW_ERR_BUSY);
            CHECK(efw_scheduler_unregister("generated_epoch_task") == EFW_OK);
            CHECK(efw_app_generated_tick(&runtime) == EFW_OK);
            CHECK(sequence_count == 1u && sequence[0] == 'T');
            CHECK(efw_app_generated_register_scheduler_task(&runtime,
                                                             "generated_rebound_task",
                                                             5u,
                                                             &scheduler_handle) == EFW_OK);
            CHECK(efw_app_generated_tick(&runtime) == EFW_ERR_BUSY);
        }
    }

    {
        static const efw_app_generated_runtime_t host_runtime = {
            0,
            host_generated_tick
        };
        efw_scheduler_handle_t host_handle;
        const efw_scheduler_slot_t *host_slot;

        host_tick_count = 0u;
        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_host_init() == EFW_OK);
        efw_app_set_time_provider(host_time_ms, 0);
        efw_platform_host_set_time(100u, 100000u);
        CHECK(efw_scheduler_set_time_providers(host_time_ms, host_time_us, 0) == EFW_OK);
        CHECK(efw_app_generated_register_scheduler_task(&host_runtime, "host_pump", 1u,
                                                        &host_handle) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
        CHECK(efw_scheduler_tick(0u) == EFW_OK);
        CHECK(host_tick_count == 0u);
        efw_platform_host_advance_time(1u, 1000u);
        CHECK(efw_scheduler_tick(0u) == EFW_OK);
        CHECK(host_tick_count == 1u);
        efw_platform_host_advance_time(1u, 1000u);
        CHECK(efw_scheduler_tick(0u) == EFW_OK);
        CHECK(host_tick_count == 2u);
        CHECK(efw_scheduler_get_by_handle(host_handle, &host_slot) == EFW_OK);
        CHECK(host_slot->run_count == 2u);
        CHECK(host_slot->last_exec_ms == 102u);
        CHECK(host_slot->last_runtime_us == 0u);
    }
#endif
    return 0;
}
