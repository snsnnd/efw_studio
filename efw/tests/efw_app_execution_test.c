#include "efw/efw.h"
#include "efw/platform/host.h"

#include <stdatomic.h>
#include <threads.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static atomic_bool tick_entered;
static atomic_bool tick_release;
static atomic_uint tick_runs;
static atomic_bool init_entered;
static atomic_bool init_release;
static efw_status_t nested_init_tick_status;
static const efw_app_generated_runtime_t reentrant_runtime;

static void blocking_tick(void)
{
    atomic_store_explicit(&tick_entered, true, memory_order_release);
    while (!atomic_load_explicit(&tick_release, memory_order_acquire)) {
        thrd_yield();
    }
    (void)atomic_fetch_add_explicit(&tick_runs, 1u, memory_order_relaxed);
}

static void reentrant_generated_tick(void)
{
}

static void reentrant_generated_init(void)
{
    nested_init_tick_status = efw_app_generated_tick(&reentrant_runtime);
}

static const efw_app_generated_runtime_t reentrant_runtime = {
    reentrant_generated_init,
    reentrant_generated_tick
};

static void blocking_generated_init(void)
{
    atomic_store_explicit(&init_entered, true, memory_order_release);
    while (!atomic_load_explicit(&init_release, memory_order_acquire)) {
        thrd_yield();
    }
}

static const efw_app_generated_runtime_t blocking_init_runtime = {
    blocking_generated_init,
    reentrant_generated_tick
};

static efw_status_t update_step(void)
{
    return EFW_OK;
}

static int tick_worker(void *arg)
{
    const efw_app_generated_runtime_t *runtime =
        (const efw_app_generated_runtime_t *)arg;
    return efw_app_generated_tick(runtime) == EFW_OK ? 0 : 1;
}

static int init_worker(void *arg)
{
    const efw_app_generated_runtime_t *runtime =
        (const efw_app_generated_runtime_t *)arg;
    return efw_app_generated_init(runtime) == EFW_OK ? 0 : 1;
}

int main(void)
{
    static const efw_app_generated_runtime_t runtime = { 0, blocking_tick };
    static const efw_app_manifest_t manifest = { 0, 0, 0, 0, update_step };
    thrd_t worker;
    int worker_result = -1;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    atomic_init(&tick_entered, false);
    atomic_init(&tick_release, false);
    atomic_init(&tick_runs, 0u);

    CHECK(thrd_create(&worker, tick_worker, (void *)&runtime) == thrd_success);
    for (uint32_t i = 0u; i < 1000000u; ++i) {
        if (atomic_load_explicit(&tick_entered, memory_order_acquire)) break;
        thrd_yield();
    }
    CHECK(atomic_load_explicit(&tick_entered, memory_order_acquire));
    CHECK(efw_app_generated_tick(&runtime) == EFW_ERR_BUSY);
    CHECK(efw_app_update_1ms(&manifest) == EFW_ERR_BUSY);

    atomic_store_explicit(&tick_release, true, memory_order_release);
    CHECK(thrd_join(worker, &worker_result) == thrd_success);
    CHECK(worker_result == 0);
    CHECK(atomic_load_explicit(&tick_runs, memory_order_relaxed) == 1u);
    CHECK(efw_app_generated_tick(&runtime) == EFW_OK);
    CHECK(atomic_load_explicit(&tick_runs, memory_order_relaxed) == 2u);
    {
        thrd_t init_thread;
        int init_result = -1;

        atomic_init(&init_entered, false);
        atomic_init(&init_release, false);
        CHECK(thrd_create(&init_thread, init_worker,
                          (void *)&blocking_init_runtime) == thrd_success);
        for (uint32_t i = 0u; i < 1000000u; ++i) {
            if (atomic_load_explicit(&init_entered, memory_order_acquire)) break;
            thrd_yield();
        }
        CHECK(atomic_load_explicit(&init_entered, memory_order_acquire));
        CHECK(efw_app_generated_init(&blocking_init_runtime) == EFW_ERR_BUSY);
        CHECK(efw_app_generated_tick(&runtime) == EFW_ERR_BUSY);
        atomic_store_explicit(&init_release, true, memory_order_release);
        CHECK(thrd_join(init_thread, &init_result) == thrd_success);
        CHECK(init_result == 0);
    }
    nested_init_tick_status = EFW_OK;
    CHECK(efw_app_generated_init(&reentrant_runtime) == EFW_OK);
    CHECK(nested_init_tick_status == EFW_ERR_BUSY);
    return 0;
}
