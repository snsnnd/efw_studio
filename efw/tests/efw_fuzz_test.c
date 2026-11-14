#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/module_registry.h"
#include "internal/scheduler.h"
#include "efw/io.h"
#include "efw/platform/host.h"

#include <stdint.h>

#ifndef EFW_FUZZ_CASES
#define EFW_FUZZ_CASES 2048u
#endif

#ifndef EFW_FUZZ_STEPS
#define EFW_FUZZ_STEPS 64u
#endif

static uint32_t g_fuzz_clock;
static uint8_t g_async_mode;
static efw_hal_async_request_t g_async_request;
static uint8_t g_async_buffer[8];

static uint32_t fuzz_next(uint32_t *state)
{
    uint32_t value = *state;
    value ^= value << 13;
    value ^= value >> 17;
    value ^= value << 5;
    *state = value;
    return value;
}

static uint32_t fuzz_time(void *user)
{
    (void)user;
    return g_fuzz_clock;
}

static efw_status_t fuzz_hal_init(void *ctx)
{
    (void)ctx;
    return EFW_OK;
}

static efw_status_t fuzz_hal_read(void *ctx, void *buf, uint16_t len,
                                  uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t fuzz_hal_write(void *ctx, const void *buf, uint16_t len,
                                   uint16_t *actual)
{
    (void)ctx;
    (void)buf;
    if (actual) *actual = len;
    return EFW_OK;
}

static efw_status_t fuzz_hal_ioctl(void *ctx, uint32_t cmd, void *arg)
{
    (void)ctx;
    (void)cmd;
    (void)arg;
    return EFW_OK;
}

static efw_status_t fuzz_async_start(void *ctx, efw_hal_async_request_t *request)
{
    (void)ctx;
    if (g_async_mode == 0u) {
        return efw_hal_async_complete(request, request->length);
    }
    if (g_async_mode == 1u) return EFW_OK;
    return EFW_ERR_IO;
}

static efw_status_t fuzz_async_cancel(void *ctx, efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_OK;
}

static efw_status_t fuzz_module_callback(void *ctx)
{
    (void)ctx;
    return EFW_OK;
}

static efw_status_t fuzz_task_callback(void *ctx)
{
    (void)ctx;
    return EFW_OK;
}

static const efw_hal_async_ops_t fuzz_async_ops = {
    fuzz_async_start,
    fuzz_async_cancel
};

static const efw_hal_ops_t fuzz_hal = {
    "fuzz_hal", EFW_HAL_CUSTOM, 0u, 0,
    fuzz_hal_init, fuzz_hal_read, fuzz_hal_write, fuzz_hal_ioctl,
    &fuzz_async_ops
};

static const efw_module_ops_t fuzz_module = {
    "fuzz_module", EFW_MODULE_CUSTOM, 1u, 0,
    fuzz_module_callback, fuzz_module_callback,
    fuzz_module_callback, fuzz_module_callback, { 0 }, 0
};

static const efw_scheduler_task_def_t fuzz_task = {
    "fuzz_task", 1u, fuzz_task_callback, 0,
    0u, 0u,
    EFW_MODULE_CRITICALITY_BEST_EFFORT,
    EFW_MODULE_OVERRUN_RECORD,
    EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
};

static const efw_module_config_t fuzz_module_schedule = {
    1u, 0u, 0u,
    EFW_MODULE_CRITICALITY_BEST_EFFORT,
    EFW_MODULE_OVERRUN_RECORD,
    EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK
};

static const char *fuzz_name(uint32_t value)
{
    switch (value % 6u) {
    case 0u: return "fuzz_hal";
    case 1u: return "fuzz_task";
    case 2u: return "fuzz_module";
    case 3u: return "missing";
    case 4u: return "";
    default: return 0;
    }
}

static efw_handle_t fuzz_handle(uint32_t value)
{
    efw_handle_t handle = 0u;
    switch (value % 3u) {
    case 0u:
        (void)efw_hal_get_handle("fuzz_hal", &handle);
        break;
    case 1u:
        (void)efw_scheduler_get_handle("fuzz_task", &handle);
        break;
    default:
        (void)efw_module_get_handle("fuzz_module", &handle);
        break;
    }
    return handle != 0u ? handle : (efw_handle_t)(value | 1u);
}

static void fuzz_reset(uint32_t seed)
{
    g_fuzz_clock = seed;
    g_async_mode = 0u;
    (void)efw_init();
    (void)efw_platform_host_init();
    (void)efw_scheduler_set_time_providers(fuzz_time, 0, 0);
    (void)efw_hal_register(&fuzz_hal);
    (void)efw_module_register(&fuzz_module);
    (void)efw_hal_async_request_init(&g_async_request,
                                     EFW_HAL_ASYNC_READ,
                                     g_async_buffer,
                                     sizeof(g_async_buffer),
                                     seed);
}

static void fuzz_io_step(uint32_t value)
{
    uint8_t data[8] = { 0 };
    uint16_t actual = 0u;
    const char *name = fuzz_name(value);

    switch (value % 4u) {
    case 0u:
        (void)efw_hal_init_device(name);
        break;
    case 1u:
        (void)efw_hal_read(name, data, sizeof(data), &actual);
        break;
    case 2u:
        (void)efw_hal_write(name, data, sizeof(data), &actual);
        break;
    default:
        (void)efw_hal_ioctl(name, value, data);
        break;
    }
}

static void fuzz_dependency_step(uint32_t value)
{
    if ((value & 1u) != 0u) {
        (void)efw_dependency_add(EFW_DEPENDENCY_CUSTOM,
                                 "fuzz_consumer",
                                 EFW_DEPENDENCY_CUSTOM,
                                 "fuzz_provider");
    } else {
        (void)efw_dependency_remove(EFW_DEPENDENCY_CUSTOM,
                                    "fuzz_consumer",
                                    EFW_DEPENDENCY_CUSTOM,
                                    "fuzz_provider");
    }
    (void)efw_dependency_has_dependents(EFW_DEPENDENCY_CUSTOM,
                                        "fuzz_provider");
}

static void fuzz_lifecycle_step(uint32_t value)
{
    switch (value % 5u) {
    case 0u:
        (void)efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN);
        break;
    case 1u:
        (void)efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING);
        break;
    case 2u:
        (void)efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE);
        break;
    case 3u:
        (void)efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP);
        break;
    default:
        (void)efw_lifecycle_transition(EFW_LIFECYCLE_CONFIGURING);
        break;
    }
}

static void fuzz_async_step(uint32_t value)
{
    switch (value % 5u) {
    case 0u:
        (void)efw_hal_async_request_init(&g_async_request,
                                         (efw_hal_async_direction_t)(value & 1u),
                                         g_async_buffer,
                                         (uint16_t)(value % (sizeof(g_async_buffer) + 1u)),
                                         value);
        break;
    case 1u:
        g_async_mode = (uint8_t)(value % 3u);
        if ((value & 1u) != 0u) {
            (void)efw_hal_async_start("fuzz_hal", &g_async_request);
        } else {
            (void)efw_hal_async_start_handle(fuzz_handle(value), &g_async_request);
        }
        break;
    case 2u:
        (void)efw_hal_async_complete(&g_async_request,
                                     (uint16_t)(value % (sizeof(g_async_buffer) + 2u)));
        break;
    case 3u:
        (void)efw_hal_async_fail(&g_async_request, EFW_ERR_IO);
        break;
    default:
        if ((value & 1u) != 0u) {
            (void)efw_hal_async_cancel("fuzz_hal", &g_async_request);
        } else {
            (void)efw_hal_async_cancel_handle(fuzz_handle(value), &g_async_request);
        }
        break;
    }
}

static void fuzz_inspect(uint32_t value)
{
    const efw_scheduler_slot_t *scheduler_slot = 0;
    efw_module_lifecycle_state_t module_state;
    efw_hal_async_state_t async_state;

    (void)efw_scheduler_get(fuzz_name(value), &scheduler_slot);
    (void)efw_module_get_state("fuzz_module", &module_state);
    async_state = efw_hal_async_get_state(&g_async_request);
    (void)async_state;
    (void)efw_hal_async_get_result(&g_async_request);
    (void)efw_hal_async_get_actual(&g_async_request);
    (void)efw_hal_count();
    (void)efw_scheduler_task_count();
    (void)efw_module_count();
    (void)efw_dependency_count();
}

static void fuzz_step(uint32_t *state)
{
    uint32_t value = fuzz_next(state);
    switch (value % 32u) {
    case 0u:
        fuzz_reset(value | 1u);
        break;
    case 1u:
        g_fuzz_clock += value & 31u;
        (void)efw_scheduler_tick(value & 31u);
        break;
    case 2u:
        (void)efw_scheduler_register(&fuzz_task);
        break;
    case 3u:
        (void)efw_scheduler_unregister(fuzz_name(value));
        break;
    case 4u:
        (void)efw_scheduler_pause(fuzz_name(value));
        break;
    case 5u:
        (void)efw_scheduler_resume(fuzz_name(value));
        break;
    case 6u:
        (void)efw_scheduler_request_release(fuzz_handle(value));
        break;
    case 7u:
        (void)efw_scheduler_pause_handle(fuzz_handle(value));
        break;
    case 8u:
        (void)efw_scheduler_resume_handle(fuzz_handle(value));
        break;
    case 9u:
        (void)efw_scheduler_set_time_providers(fuzz_time, 0, 0);
        break;
    case 10u:
        (void)efw_module_register(&fuzz_module);
        break;
    case 11u:
        (void)efw_module_unregister(fuzz_name(value));
        break;
    case 12u:
        (void)efw_module_init(fuzz_name(value));
        break;
    case 13u:
        (void)efw_module_start(fuzz_name(value));
        break;
    case 14u:
        (void)efw_module_poll(fuzz_name(value));
        break;
    case 15u:
        (void)efw_module_stop(fuzz_name(value));
        break;
    case 16u:
    {
        efw_scheduler_handle_t bridge_handle;
        (void)efw_module_register_scheduler_task("fuzz_module",
                                                 &fuzz_module_schedule,
                                                 &bridge_handle);
        break;
    }
    case 17u:
        (void)efw_module_unregister_scheduler_task("fuzz_module");
        break;
    case 18u:
        (void)efw_hal_register(&fuzz_hal);
        break;
    case 19u:
        (void)efw_hal_unregister(fuzz_name(value));
        break;
    case 20u:
        fuzz_io_step(value);
        break;
    case 21u:
    case 22u:
    case 23u:
    case 24u:
    case 25u:
        fuzz_async_step(value);
        break;
    case 26u:
        fuzz_dependency_step(value);
        break;
    case 27u:
        fuzz_lifecycle_step(value);
        break;
    default:
        fuzz_inspect(value);
        break;
    }
}

int main(void)
{
    for (uint32_t case_index = 0u; case_index < EFW_FUZZ_CASES; ++case_index) {
        uint32_t state = 0x9e3779b9u ^ (case_index * 0x85ebca6bu);
        fuzz_reset(state);
        for (uint32_t step = 0u; step < EFW_FUZZ_STEPS; ++step) {
            fuzz_step(&state);
        }
    }
    return 0;
}
