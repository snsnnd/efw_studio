#include "efw/core/execution_guard.h"

#include <stdatomic.h>
#include <threads.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

enum { THREAD_COUNT = 2, ITERATIONS = 10000 };

static efw_execution_guard_t guard;
static int owner_token;
static int other_owner_token;
static atomic_uint counter;
static atomic_uint in_critical;
static atomic_bool failed;

static int worker(void *arg)
{
    (void)arg;
    for (unsigned i = 0u; i < ITERATIONS; ++i) {
        while (efw_execution_guard_try_acquire(&guard, &owner_token) == EFW_ERR_BUSY) {
            thrd_yield();
        }
        if (atomic_fetch_add_explicit(&in_critical, 1u, memory_order_relaxed) != 0u) {
            atomic_store_explicit(&failed, true, memory_order_relaxed);
        }
        (void)atomic_fetch_add_explicit(&counter, 1u, memory_order_relaxed);
        (void)atomic_fetch_sub_explicit(&in_critical, 1u, memory_order_relaxed);
        if (efw_execution_guard_release(&guard, &owner_token) != EFW_OK) {
            atomic_store_explicit(&failed, true, memory_order_relaxed);
        }
    }
    return 0;
}

int main(void)
{
    thrd_t threads[THREAD_COUNT];
    int result = 0;

    CHECK(efw_execution_guard_init(NULL, &owner_token) == EFW_ERR_INVALID);
    CHECK(efw_execution_guard_init(&guard, NULL) == EFW_ERR_INVALID);
    CHECK(efw_execution_guard_init(&guard, &owner_token) == EFW_OK);
    CHECK(efw_execution_guard_try_acquire(&guard, &other_owner_token) == EFW_ERR_INVALID_STATE);
    CHECK(efw_execution_guard_try_acquire(&guard, &owner_token) == EFW_OK);
    CHECK(efw_execution_guard_try_acquire(&guard, &owner_token) == EFW_ERR_BUSY);
    CHECK(efw_execution_guard_release(&guard, &other_owner_token) == EFW_ERR_INVALID_STATE);
    CHECK(efw_execution_guard_release(&guard, &owner_token) == EFW_OK);
    CHECK(efw_execution_guard_release(&guard, &owner_token) == EFW_ERR_INVALID_STATE);

    atomic_init(&counter, 0u);
    atomic_init(&in_critical, 0u);
    atomic_init(&failed, false);
    for (int i = 0; i < THREAD_COUNT; ++i) {
        CHECK(thrd_create(&threads[i], worker, NULL) == thrd_success);
    }
    for (int i = 0; i < THREAD_COUNT; ++i) {
        CHECK(thrd_join(threads[i], &result) == thrd_success);
        CHECK(result == 0);
    }
    CHECK(!atomic_load_explicit(&failed, memory_order_relaxed));
    CHECK(atomic_load_explicit(&counter, memory_order_relaxed) ==
          (unsigned)(THREAD_COUNT * ITERATIONS));
    return 0;
}
