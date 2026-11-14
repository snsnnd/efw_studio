#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "efw/platform/host.h"

#include <stdatomic.h>
#include <threads.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static atomic_bool poll_entered;
static atomic_bool poll_release;
static atomic_uint poll_runs;

static efw_status_t module_poll(void *ctx)
{
    (void)ctx;
    atomic_store_explicit(&poll_entered, true, memory_order_release);
    while (!atomic_load_explicit(&poll_release, memory_order_acquire)) {
        thrd_yield();
    }
    (void)atomic_fetch_add_explicit(&poll_runs, 1u, memory_order_relaxed);
    return EFW_OK;
}

static int poll_worker(void *arg)
{
    (void)arg;
    return efw_module_poll("single_owner_module") == EFW_OK ? 0 : 1;
}

static int poll_all_worker(void *arg)
{
    (void)arg;
    return efw_module_poll_all() == EFW_OK ? 0 : 1;
}

int main(void)
{
    static const efw_module_ops_t module = {
        "single_owner_module", EFW_MODULE_APP, 0u,
        0, 0, 0, 0, module_poll, { 0 }, 0
    };
    thrd_t worker;
    int worker_result = -1;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_module_register(&module) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_module_init(module.name) == EFW_OK);
    CHECK(efw_module_start(module.name) == EFW_OK);
    atomic_init(&poll_entered, false);
    atomic_init(&poll_release, false);
    atomic_init(&poll_runs, 0u);

    CHECK(thrd_create(&worker, poll_worker, 0) == thrd_success);
    for (uint32_t i = 0u; i < 1000000u; ++i) {
        if (atomic_load_explicit(&poll_entered, memory_order_acquire)) break;
        thrd_yield();
    }
    CHECK(atomic_load_explicit(&poll_entered, memory_order_acquire));
    CHECK(efw_module_poll(module.name) == EFW_ERR_BUSY);
    atomic_store_explicit(&poll_release, true, memory_order_release);
    CHECK(thrd_join(worker, &worker_result) == thrd_success);
    CHECK(worker_result == 0);
    CHECK(atomic_load_explicit(&poll_runs, memory_order_relaxed) == 1u);

    atomic_store_explicit(&poll_entered, false, memory_order_release);
    atomic_store_explicit(&poll_release, false, memory_order_release);
    worker_result = -1;
    CHECK(thrd_create(&worker, poll_all_worker, 0) == thrd_success);
    for (uint32_t i = 0u; i < 1000000u; ++i) {
        if (atomic_load_explicit(&poll_entered, memory_order_acquire)) break;
        thrd_yield();
    }
    CHECK(atomic_load_explicit(&poll_entered, memory_order_acquire));
    CHECK(efw_module_poll_all() == EFW_ERR_BUSY);
    CHECK(efw_module_stop(module.name) == EFW_ERR_NOT_READY);
    atomic_store_explicit(&poll_release, true, memory_order_release);
    CHECK(thrd_join(worker, &worker_result) == thrd_success);
    CHECK(worker_result == 0);
    CHECK(atomic_load_explicit(&poll_runs, memory_order_relaxed) == 2u);
    CHECK(efw_module_stop(module.name) == EFW_OK);
    return 0;
}
