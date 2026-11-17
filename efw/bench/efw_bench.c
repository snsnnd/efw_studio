/**
 * @file    efw_bench.c
 * @brief   Host-side micro-benchmarks for the EFW control-plane hot paths.
 *
 * Build with -DEFW_BUILD_BENCHMARKS=ON; this target is intentionally NOT
 * registered with ctest.  It measures:
 *   - efw_module_poll_all() with a dependency chain (topological-order cache)
 *   - efw_algo_run_handle() (handle-slot guard lookup)
 *   - efw_scheduler_tick() (precomputed budget/deadline, 32-bit tick path)
 *
 * The numbers are CPU-time based (clock()), so they are useful for relative
 * before/after comparisons on the same machine, not as absolute WCET.
 */

#include "efw/efw.h"
#include "efw/module/module.h"
#include "efw/algorithm/registry.h"
#include "internal/module_registry.h"
#include "internal/scheduler.h"

#include <stdio.h>
#include <time.h>

#define BENCH_MODULE_COUNT 16u
#define BENCH_ALGO_COUNT 16u
#define BENCH_TASK_COUNT 16u
#define BENCH_MODULE_ITERS 100000u
#define BENCH_ALGO_ITERS 100000u
#define BENCH_TICK_ITERS 100000u

static unsigned long long g_module_polls;
static unsigned long long g_algo_runs;
static unsigned long long g_task_runs;

static efw_status_t bench_module_poll(void *ctx)
{
    (void)ctx;
    ++g_module_polls;
    return EFW_OK;
}

static efw_status_t bench_algo_run(void *ctx, const void *in, uint16_t in_size,
                                   void *out, uint16_t out_size)
{
    (void)ctx;
    (void)in;
    (void)in_size;
    (void)out;
    (void)out_size;
    ++g_algo_runs;
    return EFW_OK;
}

static efw_status_t bench_task_fn(void *ctx)
{
    (void)ctx;
    ++g_task_runs;
    return EFW_OK;
}

static double bench_now_us(void)
{
    return (double)clock() * 1000000.0 / (double)CLOCKS_PER_SEC;
}

static void bench_print(const char *name, unsigned long long executions,
                        double elapsed_us)
{
    double per_call = elapsed_us / (double)executions;
    printf("%-30s %10llu calls  %10.3f us/call  %10.1f calls/s\n",
           name, executions, per_call,
           per_call > 0.0 ? 1000000.0 / per_call : 0.0);
}

static int bench_module_poll_all(void)
{
    static char names[BENCH_MODULE_COUNT][24];
    static efw_module_ops_t ops[BENCH_MODULE_COUNT];
    double start;
    double elapsed;
    unsigned i;

    if (efw_init() != EFW_OK) return 1;
    for (i = 0u; i < BENCH_MODULE_COUNT; ++i) {
        (void)snprintf(names[i], sizeof(names[i]), "bench_m%u", i);
        ops[i] = (efw_module_ops_t){
            .name = names[i],
            .type = EFW_MODULE_APP,
            .poll = bench_module_poll
        };
        if (efw_module_register(&ops[i]) != EFW_OK) return 1;
    }
    /* A chain makes the topological order non-trivial. */
    for (i = 1u; i < BENCH_MODULE_COUNT; ++i) {
        if (efw_module_add_dependency(names[i], names[i - 1u]) != EFW_OK) return 1;
    }
    if (efw_module_init_all() != EFW_OK) return 1;
    if (efw_module_start_all() != EFW_OK) return 1;
    if (efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) != EFW_OK) return 1;
    if (efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) != EFW_OK) return 1;

    start = bench_now_us();
    for (i = 0u; i < BENCH_MODULE_ITERS; ++i) {
        if (efw_module_poll_all() != EFW_OK) return 1;
    }
    elapsed = bench_now_us() - start;
    if (g_module_polls != (unsigned long long)BENCH_MODULE_ITERS * BENCH_MODULE_COUNT) {
        return 1;
    }
    bench_print("module_poll_all (16 modules)",
                (unsigned long long)BENCH_MODULE_ITERS * BENCH_MODULE_COUNT,
                elapsed);
    return 0;
}

static int bench_algorithm_run(void)
{
    static char names[BENCH_ALGO_COUNT][24];
    static efw_algo_ops_t ops[BENCH_ALGO_COUNT];
    efw_algo_handle_t handles[BENCH_ALGO_COUNT];
    double start;
    double elapsed;
    unsigned i;

    if (efw_init() != EFW_OK) return 1;
    if (efw_algo_registry_init() != EFW_OK) return 1;
    for (i = 0u; i < BENCH_ALGO_COUNT; ++i) {
        (void)snprintf(names[i], sizeof(names[i]), "bench_a%u", i);
        ops[i] = (efw_algo_ops_t){
            { names[i], EFW_COMPUTE_KIND_ALGORITHM, 0, 0, bench_algo_run },
            EFW_ALGO_CUSTOM
        };
        if (efw_algo_register(&ops[i]) != EFW_OK) return 1;
        if (efw_algo_get_handle(names[i], &handles[i]) != EFW_OK) return 1;
    }
    if (efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) != EFW_OK) return 1;
    if (efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) != EFW_OK) return 1;

    start = bench_now_us();
    for (i = 0u; i < BENCH_ALGO_ITERS; ++i) {
        unsigned a;
        for (a = 0u; a < BENCH_ALGO_COUNT; ++a) {
            if (efw_algo_run_handle(handles[a], 0, 0u, 0, 0u) != EFW_OK) return 1;
        }
    }
    elapsed = bench_now_us() - start;
    bench_print("algo_run_handle (16 algos)",
                (unsigned long long)BENCH_ALGO_ITERS * BENCH_ALGO_COUNT,
                elapsed);
    return 0;
}

static int bench_scheduler_tick(void)
{
    static char names[BENCH_TASK_COUNT][24];
    static efw_scheduler_task_descriptor_t tasks[BENCH_TASK_COUNT];
    double start;
    double elapsed;
    unsigned i;

    if (efw_init() != EFW_OK) return 1;
    for (i = 0u; i < BENCH_TASK_COUNT; ++i) {
        (void)snprintf(names[i], sizeof(names[i]), "bench_t%u", i);
        tasks[i] = (efw_scheduler_task_descriptor_t){
            .name = names[i],
            .fn = bench_task_fn,
            .ctx = 0,
            .config = { .period_ms = 1u }
        };
        if (efw_scheduler_register_descriptor(&tasks[i]) != EFW_OK) return 1;
    }

    start = bench_now_us();
    for (i = 0u; i < BENCH_TICK_ITERS; ++i) {
        if (efw_scheduler_tick(1u) != EFW_OK) return 1;
    }
    elapsed = bench_now_us() - start;
    if (g_task_runs == 0u) return 1;
    bench_print("scheduler_tick (16 tasks)",
                (unsigned long long)BENCH_TICK_ITERS * BENCH_TASK_COUNT,
                elapsed);
    return 0;
}

static int bench_module_bridge_tick(void)
{
    static char names[BENCH_MODULE_COUNT][24];
    static efw_module_ops_t ops[BENCH_MODULE_COUNT];
    double start;
    double elapsed;
    unsigned i;
    unsigned long long before;

    if (efw_init() != EFW_OK) return 1;
    for (i = 0u; i < BENCH_MODULE_COUNT; ++i) {
        (void)snprintf(names[i], sizeof(names[i]), "bridge_m%u", i);
        ops[i] = (efw_module_ops_t){
            .name = names[i],
            .type = EFW_MODULE_APP,
            .poll = bench_module_poll
        };
        ops[i].config.period_ms = 1u;
        if (efw_module_register(&ops[i]) != EFW_OK) return 1;
    }
    if (efw_module_init_all() != EFW_OK) return 1;
    if (efw_module_start_all() != EFW_OK) return 1;
    if (efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) != EFW_OK) return 1;
    if (efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) != EFW_OK) return 1;

    before = g_module_polls;
    start = bench_now_us();
    for (i = 0u; i < BENCH_TICK_ITERS; ++i) {
        if (efw_scheduler_tick(1u) != EFW_OK) return 1;
    }
    elapsed = bench_now_us() - start;
    if (g_module_polls == before) return 1;
    bench_print("module_bridge_tick (16 bridges)",
                (unsigned long long)BENCH_TICK_ITERS * BENCH_MODULE_COUNT,
                elapsed);
    return 0;
}

int main(void)
{
    int failed = 0;

    failed |= bench_module_poll_all();
    failed |= bench_algorithm_run();
    failed |= bench_scheduler_tick();
    failed |= bench_module_bridge_tick();

    if (failed) {
        fprintf(stderr, "benchmark setup/assertion failed\n");
        return 1;
    }
    return 0;
}
