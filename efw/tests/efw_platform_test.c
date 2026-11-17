#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "efw/platform/host.h"

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t fake_fault_calls;
static efw_platform_fault_action_t fake_last_fault_action;
static efw_status_t fake_fault_status;

static uint32_t fake_time_ms(void *user)
{
    (void)user;
    return 0u;
}

static uint32_t fake_time_us(void *user)
{
    (void)user;
    return 0u;
}

static uint32_t fake_cycle_counter(void *user)
{
    (void)user;
    return 0u;
}

static efw_platform_critical_state_t fake_critical_enter(void *user)
{
    (void)user;
    return 0u;
}

static void fake_critical_exit(void *user, efw_platform_critical_state_t state)
{
    (void)user;
    (void)state;
}

static void fake_memory_barrier(void *user)
{
    (void)user;
}

static bool fake_in_isr(void *user)
{
    (void)user;
    return false;
}

static efw_status_t fake_fault_action(efw_platform_fault_action_t action, void *user)
{
    (void)user;
    ++fake_fault_calls;
    fake_last_fault_action = action;
    return fake_fault_status;
}

int main(void)
{
    efw_platform_critical_state_t outer_state;
    efw_platform_critical_state_t inner_state;
    uint8_t event_value = 1u;

    CHECK(efw_init() == EFW_OK);
    CHECK(!efw_platform_is_initialized());
    CHECK(efw_platform_fault_action(EFW_PLATFORM_FAULT_SAFE_STATE) == EFW_ERR_NOT_READY);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_event_queue_post(1u, &event_value, sizeof(event_value)) == EFW_ERR_NOT_READY);
    CHECK(efw_event_queue_process() == EFW_ERR_NOT_READY);
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_platform_is_initialized());

    efw_platform_host_set_time(123u, 456789u);
    CHECK(efw_platform_time_ms() == 123u);
    CHECK(efw_platform_time_us() == 456789u);
    efw_platform_host_advance_time(7u, 11u);
    CHECK(efw_platform_time_ms() == 130u);
    CHECK(efw_platform_time_us() == 456800u);
    efw_platform_host_set_cycle_counter(0xFFFFFFF0u);
    CHECK(efw_platform_cycle_counter() == 0xFFFFFFF0u);
    CHECK(efw_platform_cycle_counter_hz() == 1000000u);
    efw_platform_host_advance_cycle_counter(32u);
    CHECK(efw_platform_cycle_counter() == 16u);

    CHECK(efw_platform_host_critical_depth() == 0u);
    outer_state = efw_platform_critical_enter();
    CHECK(outer_state == 0u);
    CHECK(efw_platform_host_critical_depth() == 1u);
    inner_state = efw_platform_critical_enter();
    CHECK(inner_state == 1u);
    CHECK(efw_platform_host_critical_depth() == 2u);
    efw_platform_critical_exit(inner_state);
    CHECK(efw_platform_host_critical_depth() == 1u);
    efw_platform_critical_exit(outer_state);
    CHECK(efw_platform_host_critical_depth() == 0u);

    CHECK(efw_platform_host_barrier_count() == 0u);
    efw_platform_memory_barrier();
    CHECK(efw_platform_host_barrier_count() == 1u);
    CHECK(!efw_platform_in_isr());
    efw_platform_host_set_isr(true);
    CHECK(efw_platform_in_isr());
    efw_platform_host_set_isr(false);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_ERR_FROZEN);

    {
        static const efw_platform_ops_t invalid_cycle_ops = {
            .time_ms = fake_time_ms,
            .time_us = fake_time_us,
            .critical_enter = fake_critical_enter,
            .critical_exit = fake_critical_exit,
            .memory_barrier = fake_memory_barrier,
            .in_isr = fake_in_isr,
            .user = 0,
            .fault_action = fake_fault_action,
            .cycle_counter = fake_cycle_counter,
            .cycle_counter_hz = 0u
        };
        static const efw_platform_ops_t fake_ops = {
            .time_ms = fake_time_ms,
            .time_us = fake_time_us,
            .critical_enter = fake_critical_enter,
            .critical_exit = fake_critical_exit,
            .memory_barrier = fake_memory_barrier,
            .in_isr = fake_in_isr,
            .user = 0,
            .fault_action = fake_fault_action
        };

        CHECK(efw_init() == EFW_OK);
        CHECK(efw_platform_init(&invalid_cycle_ops) == EFW_ERR_INVALID);
        fake_fault_calls = 0u;
        fake_last_fault_action = EFW_PLATFORM_FAULT_REQUEST_RESET;
        fake_fault_status = EFW_OK;
        CHECK(efw_platform_init(&fake_ops) == EFW_OK);
        CHECK(efw_platform_fault_action(EFW_PLATFORM_FAULT_WATCHDOG_TRIP) == EFW_OK);
        CHECK(fake_fault_calls == 1u &&
              fake_last_fault_action == EFW_PLATFORM_FAULT_WATCHDOG_TRIP);
        CHECK(efw_platform_fault_action((efw_platform_fault_action_t)99) ==
              EFW_ERR_INVALID);
        CHECK(efw_platform_fault_action((efw_platform_fault_action_t)-1) ==
              EFW_ERR_INVALID);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
        CHECK(fake_fault_calls == 2u &&
              fake_last_fault_action == EFW_PLATFORM_FAULT_SAFE_STATE);

        CHECK(efw_platform_fault_action(EFW_PLATFORM_FAULT_SAFE_STATE) == EFW_OK);
        CHECK(fake_fault_calls == 3u &&
              fake_last_fault_action == EFW_PLATFORM_FAULT_SAFE_STATE);

        CHECK(efw_init() == EFW_OK);
        fake_fault_calls = 0u;
        fake_fault_status = EFW_ERR_IO;
        CHECK(efw_platform_init(&fake_ops) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
        CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_ERR_IO);
        CHECK(efw_lifecycle_get_state() == EFW_LIFECYCLE_SAFE_STOP);
        CHECK(fake_fault_calls == 1u &&
              fake_last_fault_action == EFW_PLATFORM_FAULT_SAFE_STATE);
        CHECK(efw_platform_fault_action(EFW_PLATFORM_FAULT_SAFE_STATE) == EFW_ERR_IO);
        CHECK(fake_fault_calls == 2u);
    }
    return 0;
}
