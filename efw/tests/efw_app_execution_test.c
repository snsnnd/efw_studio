#include "efw/efw.h"
#include "internal/app_runtime.h"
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
static efw_app_t app;

static efw_status_t blocking_poll(void *ctx)
{
    (void)ctx;
    atomic_store_explicit(&poll_entered, true, memory_order_release);
    while (!atomic_load_explicit(&poll_release, memory_order_acquire)) {
        thrd_yield();
    }
    (void)atomic_fetch_add_explicit(&poll_runs, 1u, memory_order_relaxed);
    return EFW_OK;
}

static const efw_module_ops_t blocking_module = {
    .name = "blocking_module", .type = EFW_MODULE_APP, .ctx = 0,
    .poll = blocking_poll, .config = { .period_ms = 10u }
};

static int step_worker(void *arg)
{
    return efw_app_step((efw_app_t *)arg) == EFW_OK ? 0 : 1;
}

int main(void)
{
    thrd_t worker;
    int worker_result = -1;
    efw_module_handle_t handle;

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_app_prepare(&app, efw_platform_host_init) == EFW_OK);
    CHECK(efw_app_add_module(&app, &blocking_module, &handle) == EFW_OK);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_start(&app) == EFW_OK);

    atomic_init(&poll_entered, false);
    atomic_init(&poll_release, false);
    atomic_init(&poll_runs, 0u);

    /* A step that is already executing owns the app; every other entry is busy. */
    CHECK(thrd_create(&worker, step_worker, &app) == thrd_success);
    for (uint32_t i = 0u; i < 1000000u; ++i) {
        if (atomic_load_explicit(&poll_entered, memory_order_acquire)) break;
        thrd_yield();
    }
    CHECK(atomic_load_explicit(&poll_entered, memory_order_acquire));
    CHECK(efw_app_step(&app) == EFW_ERR_BUSY);
    CHECK(efw_app_start(&app) == EFW_ERR_BUSY);
    CHECK(efw_app_stop(&app) == EFW_ERR_BUSY);
    CHECK(efw_app_add_module(&app, &blocking_module, &handle) == EFW_ERR_BUSY);
    CHECK(atomic_load_explicit(&poll_runs, memory_order_relaxed) == 0u);

    atomic_store_explicit(&poll_release, true, memory_order_release);
    CHECK(thrd_join(worker, &worker_result) == thrd_success);
    CHECK(worker_result == 0);
    CHECK(atomic_load_explicit(&poll_runs, memory_order_relaxed) == 1u);

    /* The guard must be released after a successful step. */
    CHECK(efw_app_step(&app) == EFW_OK);
    CHECK(efw_app_stop(&app) == EFW_OK);
    CHECK(efw_app_step(&app) == EFW_ERR_INVALID_STATE);
    CHECK(efw_app_stop(&app) == EFW_OK);
    return 0;
}
