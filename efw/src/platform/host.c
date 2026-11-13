#include "efw/platform/host.h"
#include <stdatomic.h>

static _Atomic(uint32_t) g_host_time_ms;
static _Atomic(uint32_t) g_host_time_us;
static _Atomic(uint32_t) g_host_cycle_counter;
static atomic_flag g_host_critical_lock = ATOMIC_FLAG_INIT;
static _Thread_local uint32_t g_host_critical_depth;
static _Atomic(uint32_t) g_host_barrier_count;
static _Thread_local bool g_host_in_isr;

static uint32_t host_time_ms(void *user)
{
    EFW_UNUSED(user);
    return atomic_load_explicit(&g_host_time_ms, memory_order_relaxed);
}

static uint32_t host_time_us(void *user)
{
    EFW_UNUSED(user);
    return atomic_load_explicit(&g_host_time_us, memory_order_relaxed);
}

static uint32_t host_cycle_counter(void *user)
{
    EFW_UNUSED(user);
    return atomic_load_explicit(&g_host_cycle_counter, memory_order_relaxed);
}

static efw_platform_critical_state_t host_critical_enter(void *user)
{
    uint32_t previous_depth = g_host_critical_depth;
    EFW_UNUSED(user);
    if (previous_depth == 0u) {
        while (atomic_flag_test_and_set_explicit(&g_host_critical_lock,
                                                  memory_order_acquire)) {
        }
    }
    if (g_host_critical_depth != UINT32_MAX) {
        ++g_host_critical_depth;
    }
    return previous_depth;
}

static void host_critical_exit(void *user, efw_platform_critical_state_t state)
{
    EFW_UNUSED(user);
    g_host_critical_depth = state;
    if (state == 0u) {
        atomic_flag_clear_explicit(&g_host_critical_lock, memory_order_release);
    }
}

static void host_memory_barrier(void *user)
{
    EFW_UNUSED(user);
    (void)atomic_fetch_add_explicit(&g_host_barrier_count, 1u, memory_order_relaxed);
}

static bool host_in_isr(void *user)
{
    EFW_UNUSED(user);
    return g_host_in_isr;
}

static const efw_platform_ops_t g_host_ops = {
    host_time_ms,
    host_time_us,
    host_critical_enter,
    host_critical_exit,
    host_memory_barrier,
    host_in_isr,
    0,
    0,
    host_cycle_counter,
    1000000u
};

efw_status_t efw_platform_host_init(void)
{
    efw_status_t s = efw_platform_init(&g_host_ops);
    if (s != EFW_OK) return s;
    atomic_store_explicit(&g_host_time_ms, 0u, memory_order_relaxed);
    atomic_store_explicit(&g_host_time_us, 0u, memory_order_relaxed);
    atomic_store_explicit(&g_host_cycle_counter, 0u, memory_order_relaxed);
    atomic_flag_clear_explicit(&g_host_critical_lock, memory_order_release);
    g_host_critical_depth = 0u;
    atomic_store_explicit(&g_host_barrier_count, 0u, memory_order_relaxed);
    g_host_in_isr = false;
    return EFW_OK;
}

void efw_platform_host_set_time(uint32_t time_ms, uint32_t time_us)
{
    atomic_store_explicit(&g_host_time_ms, time_ms, memory_order_relaxed);
    atomic_store_explicit(&g_host_time_us, time_us, memory_order_relaxed);
}

void efw_platform_host_advance_time(uint32_t delta_ms, uint32_t delta_us)
{
    (void)atomic_fetch_add_explicit(&g_host_time_ms, delta_ms, memory_order_relaxed);
    (void)atomic_fetch_add_explicit(&g_host_time_us, delta_us, memory_order_relaxed);
}

void efw_platform_host_set_cycle_counter(uint32_t cycles)
{
    atomic_store_explicit(&g_host_cycle_counter, cycles, memory_order_relaxed);
}

void efw_platform_host_advance_cycle_counter(uint32_t cycles)
{
    (void)atomic_fetch_add_explicit(&g_host_cycle_counter, cycles, memory_order_relaxed);
}

void efw_platform_host_set_isr(bool in_isr)
{
    g_host_in_isr = in_isr;
}

uint32_t efw_platform_host_critical_depth(void)
{
    return g_host_critical_depth;
}

uint32_t efw_platform_host_barrier_count(void)
{
    return atomic_load_explicit(&g_host_barrier_count, memory_order_relaxed);
}
