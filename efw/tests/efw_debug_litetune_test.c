#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "efw/tools.h"
#include "efw/platform/host.h"
#include "efw/debug/litetune/litetune.h"

#include <stdint.h>
#include <stdio.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            (void)fprintf(stderr, "check failed at line %d\\n", __LINE__); \
            return 1; \
        } \
    } while (0)

static uint32_t staged_value = 10u;
static const uint32_t staged_min = 0u;
static const uint32_t staged_max = 100u;
static uint32_t read_only_value = 7u;
static uint64_t next_frame_id = 1u;

static efw_status_t capture_send(const void *data, uint16_t len)
{
    (void)data;
    (void)len;
    return EFW_OK;
}

static uint64_t next_id(void)
{
    return next_frame_id++;
}

static lt_status_t stage_u32(lt_param_id_t param_id, uint32_t value)
{
    uint8_t payload[7];
    payload[0] = 1u;
    payload[1] = (uint8_t)(param_id & 0xFFu);
    payload[2] = (uint8_t)((param_id >> 8) & 0xFFu);
    payload[3] = (uint8_t)(value & 0xFFu);
    payload[4] = (uint8_t)((value >> 8) & 0xFFu);
    payload[5] = (uint8_t)((value >> 16) & 0xFFu);
    payload[6] = (uint8_t)((value >> 24) & 0xFFu);
    return lt_params_handle_param_set(1u, payload, sizeof(payload));
}

int main(void)
{
    const efw_debug_point_t *writable_point;
    const efw_debug_point_t *read_only_point;
    efw_debug_litetune_config_t config = {
        capture_send,
        next_id,
        "host-debug",
        LT_FEATURE_PARAM_GET | LT_FEATURE_PARAM_SET,
        10u,
        EFW_DEBUG_LITETUNE_SEND_SYNC
    };

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    /* M5: without efw_debug_init() the integration must fail loudly instead
     * of reporting a ready device with an empty registry. */
    CHECK(efw_debug_litetune_init(&config) == EFW_ERR_NOT_READY);
    CHECK(efw_debug_init() == EFW_OK);
    CHECK(efw_debug_register_writable("tuning.value", EFW_DEBUG_TYPE_U32,
                                     &staged_value, &staged_min,
                                     &staged_max) == EFW_OK);
    CHECK(efw_debug_register_custom("monitor.value", EFW_DEBUG_TYPE_U32,
                                    &read_only_value) == EFW_OK);
    CHECK(efw_debug_find("tuning.value", &writable_point) == EFW_OK);
    CHECK(efw_debug_find("monitor.value", &read_only_point) == EFW_OK);
    CHECK(writable_point->writable == 1u);
    CHECK(read_only_point->writable == 0u);

    CHECK(efw_debug_litetune_init(&config) == EFW_OK);
    CHECK(efw_debug_litetune_is_ready() == 1u);
    CHECK(efw_debug_litetune_init(&config) == EFW_ERR_ALREADY_EXISTS);
    CHECK(efw_debug_litetune_register_all() == 2);
    CHECK(efw_debug_litetune_sync_all() == (int)EFW_ERR_INVALID_STATE);

    lt_state_set_negotiated(LT_FEATURE_PARAM_GET | LT_FEATURE_PARAM_SET,
                             (uint16_t)LT_RAW_FRAME_SIZE, 100u);
    lt_state_set(LT_STATE_CONNECTED);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);

    CHECK(stage_u32((lt_param_id_t)writable_point->param_id, 42u) == LT_STATUS_OK);
    CHECK(staged_value == 10u);
    CHECK(efw_debug_litetune_sync_all() == 1);
    CHECK(staged_value == 42u);
    CHECK(efw_debug_litetune_sync_all() == 0);

    CHECK(stage_u32((lt_param_id_t)writable_point->param_id, 101u) == LT_STATUS_OK);
    CHECK(staged_value == 42u);
    CHECK(efw_debug_litetune_sync_all() == 0);
    CHECK(staged_value == 42u);

    CHECK(stage_u32((lt_param_id_t)read_only_point->param_id, 11u) == LT_STATUS_OK);
    CHECK(read_only_value == 7u);
    CHECK(efw_debug_litetune_sync_all() == 0);
    CHECK(read_only_value == 7u);

    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_debug_litetune_init(&config) == EFW_ERR_FROZEN);
    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_debug_init() == EFW_OK);
    CHECK(efw_debug_litetune_is_ready() == 0u);
    CHECK(efw_debug_litetune_register_all() == (int)EFW_ERR_UNSUPPORTED);
    CHECK(efw_debug_register_writable("tuning.value", EFW_DEBUG_TYPE_U32,
                                     &staged_value, &staged_min,
                                     &staged_max) == EFW_OK);
    CHECK(efw_debug_litetune_init(&config) == EFW_OK);
    CHECK(efw_debug_litetune_is_ready() == 1u);
    return 0;
}
