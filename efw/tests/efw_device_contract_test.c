#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "efw/compute.h"
#include "efw/devices.h"
#include "efw/algorithm/control/pid.h"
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
/* 0 = analog bright-left/dark-right, 1 = digital active-high, 2 = digital
 * active-low (both represent the black line on channel 1 / the right). */
static uint8_t g_sensor_mode;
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
    if (g_sensor_mode == 1u) {
        data->value[0] = 0u;
        data->value[1] = 1u;
    } else if (g_sensor_mode == 2u) {
        data->value[0] = 1u;
        data->value[1] = 0u;
    } else {
        data->value[0] = 100u;
        data->value[1] = 0u;
    }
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
    /* Same sign convention as the real efw_pid_run: output = Kp*(sp - fb).
     * A constant-output stub would hide an inverted feedback/error chain. */
    output->output = 0.25f * (input->setpoint - input->feedback);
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
    efw_line_follower_t binary_high = { 0 };
    efw_line_follower_t binary_low = { 0 };
    efw_line_follower_config_t config = {
        "contract.line", "contract.pid", "contract.left", "contract.right",
        weights, 0.5f, 0.0f, 1.0f, 0.01f, 1u, 0u
    };
    efw_line_follower_config_t binary_high_config = config;
    efw_line_follower_config_t binary_low_config = config;
    float error = 0.0f;
    float turn = 0.0f;

    binary_high_config.binary_mode = 1u;
    binary_high_config.active_value = 1u;
    binary_low_config.binary_mode = 1u;
    binary_low_config.active_value = 0u;

    /* Both error modes must agree: black line on the right -> error > 0. */
    {
        efw_line_tracking_data_t analog = { 2u, { 100u, 0u } };
        efw_line_tracking_data_t digital = { 2u, { 0u, 1u } };
        static const float direction_weights[2] = { -1.0f, 1.0f };
        static const float direction_table[2] = { -1.0f, 1.0f };
        CHECK(fabsf(efw_line_tracking_error_weighted(&analog, direction_weights) - 1.0f) < 0.0001f);
        CHECK(fabsf(efw_line_tracking_error_binary(&digital, direction_table, 1u) - 1.0f) < 0.0001f);
    }

    /* Pin the real PID sign convention used by the follower chain:
     * error = setpoint - feedback, so black-right feedback +1 -> output -0.25
     * with Kp=0.25. */
    {
        efw_pid_t real_pid = { 0 };
        efw_pid_input_t pid_input = { 0 };
        efw_pid_output_t pid_output = { 0 };
        real_pid.kp = 0.25f;
        pid_input.feedback = 1.0f;
        pid_input.dt = 0.01f;
        CHECK(efw_pid_run(&real_pid, &pid_input, (uint16_t)sizeof(pid_input),
                          &pid_output, (uint16_t)sizeof(pid_output)) == EFW_OK);
        CHECK(fabsf(pid_output.output + 0.25f) < 0.0001f);
    }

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
    CHECK(efw_line_follower_bind_config(&binary_high, &binary_high_config) == EFW_OK);
    CHECK(efw_line_follower_bind_config(&binary_low, &binary_low_config) == EFW_OK);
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
    /* Black line on the right -> positive turn -> left wheel faster. */
    CHECK(fabsf(error - 1.0f) < 0.0001f);
    CHECK(fabsf(turn - 0.25f) < 0.0001f);
    CHECK(fabsf(g_last_left.speed - 0.75f) < 0.0001f &&
          fabsf(g_last_left.direction - 1.0f) < 0.0001f);
    CHECK(fabsf(g_last_right.speed - 0.25f) < 0.0001f &&
          fabsf(g_last_right.direction - 1.0f) < 0.0001f);

    /* Binary mode, both polarities, must produce the same direction through
     * the full read -> error -> PID -> wheel chain. */
    g_sensor_mode = 1u;
    CHECK(efw_line_follower_update(&binary_high, &error, &turn) == EFW_OK);
    CHECK(fabsf(error - 1.0f) < 0.0001f);
    CHECK(fabsf(turn - 0.25f) < 0.0001f);
    CHECK(fabsf(g_last_left.speed - 0.75f) < 0.0001f);
    CHECK(fabsf(g_last_right.speed - 0.25f) < 0.0001f);
    g_sensor_mode = 2u;
    CHECK(efw_line_follower_update(&binary_low, &error, &turn) == EFW_OK);
    CHECK(fabsf(error - 1.0f) < 0.0001f);
    CHECK(fabsf(turn - 0.25f) < 0.0001f);
    CHECK(fabsf(g_last_left.speed - 0.75f) < 0.0001f);
    CHECK(fabsf(g_last_right.speed - 0.25f) < 0.0001f);
    g_sensor_mode = 0u;

    /* Motor differential convention: positive turn drives the left wheel
     * faster, which is a right turn. */
    CHECK(efw_motor_set_diff_limited_handle(left_handle, right_handle,
                                            0.5f, 0.1f, 0.0f, 1.0f) == EFW_OK);
    CHECK(fabsf(g_last_left.speed - 0.6f) < 0.0001f &&
          fabsf(g_last_left.direction - 1.0f) < 0.0001f);
    CHECK(fabsf(g_last_right.speed - 0.4f) < 0.0001f &&
          fabsf(g_last_right.direction - 1.0f) < 0.0001f);
    CHECK(efw_motor_set_diff_handle(left_handle, right_handle,
                                    0.5f, 0.1f) == EFW_OK);
    CHECK(fabsf(g_last_left.speed - 0.6f) < 0.0001f);
    CHECK(fabsf(g_last_right.speed - 0.4f) < 0.0001f);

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
