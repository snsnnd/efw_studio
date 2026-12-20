#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/registry.h"
#include "efw/logic.h"
#include "efw/platform/host.h"
#include <stdio.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            (void)fprintf(stderr, "check failed at line %d: %s\\n", __LINE__, #condition); \
            return 1; \
        } \
    } while (0)

static uint32_t tick_calls;
static uint32_t enter_calls;
static uint32_t exit_calls;
static uint32_t trace_calls;
static const char *trace_from;
static const char *trace_to;

static efw_status_t idle_tick(void *ctx)
{
    (void)ctx;
    ++tick_calls;
    return EFW_OK;
}

static efw_status_t run_enter(void *ctx)
{
    (void)ctx;
    ++enter_calls;
    return EFW_OK;
}

static efw_status_t run_exit(void *ctx)
{
    (void)ctx;
    ++exit_calls;
    return EFW_OK;
}

static efw_status_t failing_enter(void *ctx)
{
    (void)ctx;
    return EFW_ERR_IO;
}

static int condition_ready;

static int ready_condition(void)
{
    return condition_ready;
}

static void trace_callback(const efw_sm_context_t *ctx,
                           const char *from_state,
                           const char *to_state,
                           uint32_t time_in_state_ms,
                           void *user)
{
    (void)ctx;
    (void)time_in_state_ms;
    (void)user;
    ++trace_calls;
    trace_from = from_state;
    trace_to = to_state;
}

int main(void)
{
    static const efw_state_def_t idle = { "idle", 0, 0, idle_tick, 0 };
    static const efw_state_def_t run = { "run", 0, run_enter, 0, run_exit };
    static const efw_state_def_t failing = { "failing", 0, failing_enter, 0, 0 };
    static const efw_state_def_t priority_low = { "priority_low", 0, 0, 0, 0 };
    static const efw_state_def_t priority_high = { "priority_high", 0, 0, 0, 0 };
    static const efw_sm_transition_t transitions[] = {
        { &idle, &run, 0, 0, 5u, 1u }
    };
    static const efw_sm_transition_t priority_transitions[] = {
        { &idle, &priority_low, 0, 0, 1u, 1u },
        { &idle, &priority_high, 0, 0, 1u, 3u }
    };
    static const efw_sm_transition_t condition_transitions[] = {
        { &run, &idle, ready_condition, 0, 0u, 2u }
    };
    static const efw_sm_transition_t invalid_transitions[] = {
        { &idle, 0, 0, 0, 0u, 1u }
    };
    static efw_sm_context_t machine;
    static efw_sm_context_t failing_machine;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);

    CHECK(efw_sm_init(0, "machine", &idle, 0, 0u) == EFW_ERR_INVALID);
    CHECK(efw_sm_init(&machine, "", &idle, 0, 0u) == EFW_ERR_INVALID);
    CHECK(efw_sm_init(&machine, "machine", 0, 0, 0u) == EFW_ERR_INVALID);
    CHECK(efw_sm_init(&machine, "machine", &idle, invalid_transitions, 1u) == EFW_ERR_INVALID);

    CHECK(efw_sm_init(&machine, "priority", &idle,
                      priority_transitions, 2u) == EFW_OK);
    efw_sm_set_elapsed(&machine, 1u);
    CHECK(efw_sm_tick(&machine) == EFW_OK);
    CHECK(efw_sm_current_def(&machine) == &priority_high);
    tick_calls = 0u;
    enter_calls = 0u;
    exit_calls = 0u;
    trace_calls = 0u;

    CHECK(efw_sm_init(&failing_machine, "failing", &failing, 0, 0u) == EFW_ERR_IO);
    CHECK(failing_machine.name == 0);
    CHECK(failing_machine.current == 0);

    CHECK(efw_sm_init(&machine, "machine", &idle, transitions, 1u) == EFW_OK);
    CHECK(efw_sm_current_def(&machine) == &idle);
    CHECK(efw_name_eq(efw_sm_current_state(&machine), "idle"));
    CHECK(efw_sm_time_in_state(&machine) == 0u);

    efw_sm_set_elapsed(&machine, 3u);
    CHECK(efw_sm_time_in_state(&machine) == 3u);
    CHECK(efw_sm_tick(&machine) == EFW_OK);
    CHECK(tick_calls == 1u);
    CHECK(efw_sm_current_def(&machine) == &idle);

    efw_sm_set_elapsed(&machine, 10u);
    efw_sm_set_trace_callback(trace_callback, 0);
    CHECK(efw_sm_tick(&machine) == EFW_OK);
    CHECK(efw_sm_current_def(&machine) == &run);
    CHECK(enter_calls == 1u);
    CHECK(exit_calls == 0u);
    CHECK(trace_calls == 1u);
    CHECK(efw_name_eq(trace_from, "idle") && efw_name_eq(trace_to, "run"));

    CHECK(efw_sm_transition_to(&machine, &failing) == EFW_ERR_IO);
    CHECK(exit_calls == 1u);
    CHECK(efw_sm_current_def(&machine) == &run);
    efw_sm_set_elapsed(&machine, 42u);
    CHECK(efw_sm_init(&machine, "replacement", &failing, 0, 0u) == EFW_ERR_IO);
    CHECK(efw_sm_current_def(&machine) == &run);
    CHECK(efw_name_eq(machine.name, "machine"));
    CHECK(machine.elapsed_ms == 42u);

    CHECK(efw_sm_set_transitions(&machine, condition_transitions, 1u) == EFW_OK);
    CHECK(efw_sm_tick(&machine) == EFW_OK);
    CHECK(efw_sm_current_def(&machine) == &run);
    condition_ready = 1;
    CHECK(efw_sm_tick(&machine) == EFW_OK);
    CHECK(efw_sm_current_def(&machine) == &idle);
    condition_ready = 0;

    CHECK(efw_sm_set_transitions(&machine, 0, 0u) == EFW_OK);
    CHECK(efw_sm_tick(&machine) == EFW_OK);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_sm_set_transitions(&machine, transitions, 1u) == EFW_ERR_FROZEN);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_sm_tick(&machine) == EFW_ERR_INVALID_STATE);
    CHECK(efw_sm_transition_to(&machine, &run) == EFW_ERR_INVALID_STATE);
    efw_sm_set_elapsed(&machine, 100u);
    CHECK(efw_sm_time_in_state(&machine) != 100u);

    efw_sm_set_trace_callback(0, 0);
    return 0;
}
