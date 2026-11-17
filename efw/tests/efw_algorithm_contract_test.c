#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "internal/compute_internal.h"
#include "efw/compute.h"
#include "efw/algorithm/control/pid.h"
#include "efw/algorithm/control/ramp.h"
#include "efw/algorithm/filter/low_pass.h"
#include "efw/algorithm/filter/moving_average.h"
#include "efw/algorithm/estimator/encoder_speed.h"
#include "efw/algorithm/estimator/attitude_complementary.h"

#include <math.h>
#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static efw_status_t nested_status = EFW_OK;

static efw_status_t recursive_algorithm(void *ctx,
                                        const void *in,
                                        uint16_t in_size,
                                        void *out,
                                        uint16_t out_size)
{
    efw_status_t *nested_result = (efw_status_t *)ctx;
    (void)in;
    (void)in_size;
    (void)out;
    (void)out_size;
    *nested_result = efw_algo_run("recursive", NULL, 0u, NULL, 0u);
    return *nested_result == EFW_ERR_BUSY ? EFW_OK : EFW_ERR_INVALID_STATE;
}

static int reset_calls;

static efw_status_t recursive_reset(void *ctx)
{
    (void)ctx;
    ++reset_calls;
    return EFW_OK;
}

static const efw_algo_ops_t recursive_ops = {
    .base = { .name = "recursive", .kind = EFW_COMPUTE_KIND_ALGORITHM,
              .ctx = &nested_status, .reset = recursive_reset,
              .run = recursive_algorithm },
    .type = EFW_ALGO_CUSTOM
};

int main(void)
{
    efw_pid_t pid = {
        1.0f, 0.1f, 0.01f, 0.0f, 0.0f, 0.0f,
        -10.0f, 10.0f, -100.0f, 100.0f, 0u
    };
    efw_pid_input_t pid_input = { 2.0f, 1.0f, 0.01f, 0.0f };
    efw_pid_output_t pid_output;
    efw_ramp_t ramp = { 0.0f, 2.0f, 1.0f };
    efw_ramp_input_t ramp_input = { 1.0f, 0.1f };
    float scalar;
    efw_low_pass_t low_pass = { 0.5f, 0.0f, 0u };
    float average_storage[2] = { 0.0f, 0.0f };
    efw_moving_avg_t average = { average_storage, 2u, 0u, 0u, 0.0f };
    efw_encoder_speed_t encoder = { 0, 100.0f, 0u };
    efw_encoder_speed_input_t encoder_input = { 0, 0.01f };
    efw_attitude_complementary_t attitude = { 0.0f, 0.0f, 0.98f, 0u };
    efw_attitude_input_t attitude_input = { 0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.01f };
    efw_attitude_output_t attitude_output;
    CHECK(efw_pid_run(&pid, &pid_input, sizeof(pid_input),
                     &pid_output, sizeof(pid_output)) == EFW_OK);
    pid_input.dt = NAN;
    CHECK(efw_pid_run(&pid, &pid_input, sizeof(pid_input),
                     &pid_output, sizeof(pid_output)) == EFW_ERR_INVALID);
    pid_input.dt = 0.01f;
    pid.out_min = 10.0f;
    pid.out_max = -10.0f;
    CHECK(efw_pid_run(&pid, &pid_input, sizeof(pid_input),
                     &pid_output, sizeof(pid_output)) == EFW_ERR_RANGE);

    CHECK(efw_ramp_run(&ramp, &ramp_input, sizeof(ramp_input),
                      &scalar, sizeof(scalar)) == EFW_OK);
    ramp.rise_rate = 0.0f;
    CHECK(efw_ramp_run(&ramp, &ramp_input, sizeof(ramp_input),
                      &scalar, sizeof(scalar)) == EFW_ERR_RANGE);

    scalar = 1.0f;
    CHECK(efw_low_pass_run(&low_pass, &scalar, sizeof(scalar),
                          &scalar, sizeof(scalar)) == EFW_OK);
    low_pass.alpha = NAN;
    CHECK(efw_low_pass_run(&low_pass, &scalar, sizeof(scalar),
                          &scalar, sizeof(scalar)) == EFW_ERR_INVALID);

    scalar = 2.0f;
    CHECK(efw_moving_avg_run(&average, &scalar, sizeof(scalar),
                            &scalar, sizeof(scalar)) == EFW_OK);
    scalar = INFINITY;
    CHECK(efw_moving_avg_run(&average, &scalar, sizeof(scalar),
                            &scalar, sizeof(scalar)) == EFW_ERR_INVALID);

    CHECK(efw_encoder_speed_run(&encoder, &encoder_input, sizeof(encoder_input),
                                &scalar, sizeof(scalar)) == EFW_OK);
    encoder.pulses_per_unit = 0.0f;
    CHECK(efw_encoder_speed_run(&encoder, &encoder_input, sizeof(encoder_input),
                                &scalar, sizeof(scalar)) == EFW_ERR_INVALID);

    CHECK(efw_attitude_complementary_run(&attitude, &attitude_input,
                                         sizeof(attitude_input), &attitude_output,
                                         sizeof(attitude_output)) == EFW_OK);
    attitude_input.dt = -1.0f;
    CHECK(efw_attitude_complementary_run(&attitude, &attitude_input,
                                         sizeof(attitude_input), &attitude_output,
                                         sizeof(attitude_output)) == EFW_ERR_INVALID);

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_algo_register(&recursive_ops) == EFW_OK);
    efw_algo_handle_t recursive_handle = { 0 };
    CHECK(efw_algo_get_handle("recursive", &recursive_handle) == EFW_OK);
    CHECK(efw_algo_reset_handle(recursive_handle) == EFW_OK);
    CHECK(reset_calls == 1);
    CHECK(efw_algo_run("recursive", NULL, 0u, NULL, 0u) == EFW_OK);
    CHECK(nested_status == EFW_ERR_BUSY);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_algo_run("recursive", NULL, 0u, NULL, 0u) == EFW_ERR_INVALID_STATE);
    CHECK(efw_algo_reset_handle(recursive_handle) == EFW_OK);
    CHECK(reset_calls == 2);
    return 0;
}
