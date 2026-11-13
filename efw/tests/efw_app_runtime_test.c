#include "efw/efw.h"

#include <string.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t init_begin_count;
static uint32_t init_end_count;
static uint32_t step_end_count;
static efw_status_t step_status;
static uint32_t fault_count;
static efw_status_t fault_status;
static uint8_t fault_phase;
static efw_status_t nested_app_init_status;
static const efw_app_manifest_t reentrant_manifest;

static efw_status_t failing_step(void)
{
    return EFW_ERR_IO;
}

static efw_status_t failing_update(void)
{
    return EFW_ERR_DEADLINE;
}

static efw_status_t reentrant_init_step(void)
{
    nested_app_init_status = efw_app_init(&reentrant_manifest);
    return EFW_OK;
}

static const efw_app_manifest_t reentrant_manifest = {
    reentrant_init_step, 0, 0, 0, 0
};

static void fault_callback(const char *phase, efw_status_t status, void *user)
{
    (void)user;
    ++fault_count;
    fault_status = status;
    if (phase && strcmp(phase, "init_pools") == 0) {
        fault_phase = 1u;
    } else if (phase && strcmp(phase, "update_1ms") == 0) {
        fault_phase = 2u;
    } else if (phase && strcmp(phase, "generated.tick") == 0) {
        fault_phase = 3u;
    }
}

static void trace_callback(const char *event,
                           const char *name,
                           efw_status_t status,
                           uint32_t now_ms,
                           uint32_t duration_ms,
                           void *user)
{
    (void)name;
    (void)now_ms;
    (void)duration_ms;
    (void)user;
    if (strcmp(event, "app.init.begin") == 0) {
        ++init_begin_count;
    } else if (strcmp(event, "app.init.end") == 0) {
        ++init_end_count;
        step_status = status;
    } else if (strcmp(event, "app.step.end") == 0) {
        ++step_end_count;
    }
}

int main(void)
{
    static const efw_app_manifest_t manifest = {
        failing_step, 0, 0, 0, 0
    };
    static const efw_app_manifest_t update_manifest = {
        0, 0, 0, 0, failing_update
    };

    efw_app_set_trace_callback(trace_callback, 0);
    efw_app_set_fault_callback(fault_callback, 0);
    CHECK(efw_app_init(&manifest) == EFW_ERR_IO);
    CHECK(init_begin_count == 1u);
    CHECK(step_end_count == 1u);
    CHECK(init_end_count == 1u);
    CHECK(step_status == EFW_ERR_IO);
    CHECK(fault_count == 1u);
    CHECK(fault_status == EFW_ERR_IO);
    CHECK(fault_phase == 1u);
    nested_app_init_status = EFW_OK;
    CHECK(efw_app_init(&reentrant_manifest) == EFW_OK);
    CHECK(nested_app_init_status == EFW_ERR_BUSY);

    CHECK(efw_app_update_1ms(&update_manifest) == EFW_ERR_DEADLINE);
    CHECK(fault_count == 2u);
    CHECK(fault_status == EFW_ERR_DEADLINE);
    CHECK(fault_phase == 2u);
    CHECK(efw_app_generated_tick(0) == EFW_ERR_INVALID);
    CHECK(fault_count == 3u);
    CHECK(fault_status == EFW_ERR_INVALID);
    CHECK(fault_phase == 3u);
    return 0;
}
