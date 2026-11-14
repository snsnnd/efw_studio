#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "efw/compute.h"
#include "efw/devices.h"
#include "efw/platform/host.h"

#include <math.h>
#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static efw_line_follower_t *g_follower;
static efw_status_t g_nested_update_status;
static uint8_t g_attempt_nested_update;
static uint32_t g_sensor_reads;
static uint32_t g_left_writes;
static uint32_t g_right_writes;
static uint8_t g_invalid_sensor_count;
static uint8_t g_fail_right_once;
static efw_motor_cmd_t g_last_left;
static efw_motor_cmd_t g_last_right;

static efw_status_t follower_sensor_read(void *ctx, void *out, uint16_t out_size)
{
    efw_line_tracking_data_t *data = (efw_line_tracking_data_t *)out;
    (void)ctx;
    if (!data || out_size < sizeof(*data)) return EFW_ERR_RANGE;
    ++g_sensor_reads;
    if (g_attempt_nested_update != 0u) {
        g_attempt_nested_update = 0u;
        g_nested_update_status = efw_line_follower_update(g_follower, 0, 0);
    }
    data->count = g_invalid_sensor_count != 0u
        ? (uint8_t)(EFW_LINE_TRACKING_MAX_CHANNELS + 1u) : 2u;
    data->value[0] = 100u;
    data->value[1] = 0u;
    return EFW_OK;
}

static efw_status_t follower_pid_run(void *ctx, const void *in, uint16_t in_size,
                                     void *out, uint16_t out_size)
{
    const efw_pid_input_t *input = (const efw_pid_input_t *)in;
    efw_pid_output_t *output = (efw_pid_output_t *)out;
    (void)ctx;
    if (!input || !output || in_size < sizeof(*input) || out_size < sizeof(*output)) {
        return EFW_ERR_RANGE;
    }
    if (!isfinite(input->dt)) return EFW_ERR_INVALID;
    output->output = 0.25f;
    output->error = input->setpoint - input->feedback;
    output->feedforward = 0.0f;
    return EFW_OK;
}

static efw_status_t follower_left_write(void *ctx, const void *command, uint16_t size)
{
    (void)ctx;
    if (!command || size < sizeof(g_last_left)) return EFW_ERR_RANGE;
    g_last_left = *(const efw_motor_cmd_t *)command;
    ++g_left_writes;
    return EFW_OK;
}

static efw_status_t follower_right_write(void *ctx, const void *command, uint16_t size)
{
    (void)ctx;
    if (!command || size < sizeof(g_last_right)) return EFW_ERR_RANGE;
    if (g_fail_right_once != 0u) {
        g_fail_right_once = 0u;
        return EFW_ERR_IO;
    }
    g_last_right = *(const efw_motor_cmd_t *)command;
    ++g_right_writes;
    return EFW_OK;
}

int main(void)
{
    static const efw_sensor_ops_t sensor = {
        { .name = "contract.line", .kind = EFW_DEVICE_KIND_SENSOR },
        EFW_SENSOR_LINE_TRACKING, 2u, follower_sensor_read
    };
    static const efw_actuator_ops_t left_motor = {
        { .name = "contract.left", .kind = EFW_DEVICE_KIND_ACTUATOR },
        EFW_ACTUATOR_MOTOR, 0, 0, follower_left_write
    };
    static const efw_actuator_ops_t right_motor = {
        { .name = "contract.right", .kind = EFW_DEVICE_KIND_ACTUATOR },
        EFW_ACTUATOR_MOTOR, 0, 0, follower_right_write
    };
    static const efw_algo_ops_t pid = {
        { "contract.pid", EFW_COMPUTE_KIND_ALGORITHM, 0, 0, follower_pid_run },
    EFW_ALGO_CONTROL
    };
    static float weights[2] = { -1.0f, 1.0f };
    efw_line_follower_t follower = { 0 };
    efw_line_follower_config_t config = {
        "contract.line", "contract.pid", "contract.left", "contract.right",
        weights, 0.5f, 0.0f, 1.0f, 0.01f, 1u, 0u
    };
    float error = 0.0f;
    float turn = 0.0f;

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_sensor_register(&sensor) == EFW_OK);
    CHECK(efw_actuator_register(&left_motor) == EFW_OK);
    CHECK(efw_actuator_register(&right_motor) == EFW_OK);
    CHECK(efw_algo_register(&pid) == EFW_OK);

    /* A populated registry cannot be cleared behind borrowed handles. */
    CHECK(efw_sensor_registry_init() == EFW_ERR_BUSY);
    CHECK(efw_actuator_registry_init() == EFW_ERR_BUSY);
    CHECK(efw_algo_registry_init() == EFW_ERR_BUSY);

    config.min_speed = -0.1f;
    CHECK(efw_line_follower_bind_config(&follower, &config) == EFW_ERR_RANGE);
    config.min_speed = 0.0f;
    weights[0] = NAN;
    CHECK(efw_line_follower_bind_config(&follower, &config) == EFW_ERR_INVALID);
    weights[0] = -1.0f;
    config.base_speed = 0.5f;
    CHECK(efw_line_follower_bind_config(&follower, &config) == EFW_OK);
    g_follower = &follower;
    CHECK(efw_line_follower_update(&follower, &error, &turn) == EFW_ERR_INVALID_STATE);
    efw_actuator_handle_t left_handle = { 0 };
    efw_actuator_handle_t right_handle = { 0 };
    CHECK(efw_actuator_get_handle("contract.left", &left_handle) == EFW_OK);
    CHECK(efw_actuator_get_handle("contract.right", &right_handle) == EFW_OK);
    CHECK(efw_motor_set_diff_limited_handle(left_handle, right_handle,
                                            0.5f, 0.1f, -1.0f, 1.0f) == EFW_ERR_RANGE);

    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    g_attempt_nested_update = 1u;
    CHECK(efw_line_follower_update(&follower, &error, &turn) == EFW_OK);
    CHECK(g_nested_update_status == EFW_ERR_BUSY);
    CHECK(g_sensor_reads == 1u && g_left_writes == 1u && g_right_writes == 1u);
    CHECK(fabsf(error + 1.0f) < 0.0001f);
    CHECK(fabsf(turn - 0.25f) < 0.0001f);
    CHECK(fabsf(g_last_left.speed - 0.25f) < 0.0001f &&
          fabsf(g_last_left.direction - 1.0f) < 0.0001f);
    CHECK(fabsf(g_last_right.speed - 0.75f) < 0.0001f &&
          fabsf(g_last_right.direction - 1.0f) < 0.0001f);

    /* A malformed device sample is rejected and both outputs receive a
     * bounded safe-stop command rather than retaining the previous command. */
    g_invalid_sensor_count = 1u;
    CHECK(efw_line_follower_update(&follower, &error, &turn) == EFW_ERR_RANGE);
    CHECK(g_last_left.speed == 0.0f && g_last_left.direction == 0.0f);
    CHECK(g_last_right.speed == 0.0f && g_last_right.direction == 0.0f);
    g_invalid_sensor_count = 0u;

    /* A one-sided actuator failure also stops the already-written side. */
    g_fail_right_once = 1u;
    CHECK(efw_line_follower_update(&follower, &error, &turn) == EFW_ERR_IO);
    CHECK(g_last_left.speed == 0.0f && g_last_right.speed == 0.0f);

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_line_follower_update(&follower, 0, 0) == EFW_ERR_INVALID_HANDLE);
    return 0;
}
