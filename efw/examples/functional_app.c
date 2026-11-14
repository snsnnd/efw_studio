/* Host example: 10 ms sampling -> Mailbox -> 20 ms control -> simulated LED.
 * No user-written Module array, Scheduler bridge, or lifecycle transitions. */
#include "efw/efw.h"
#include "efw/platform/host.h"

#include <stdio.h>

typedef struct {
    efw_mailbox_t *output;
    uint32_t value;
    uint32_t runs;
} sampling_context_t;

typedef struct {
    const efw_mailbox_t *input;
    uint32_t latest;
    uint32_t runs;
    bool simulated_led;
} control_context_t;

static efw_app_t app;
static efw_module_handle_t control_handle;
static efw_module_handle_t sampling_handle;
static efw_mailbox_t samples;
static uint32_t sample_storage;
static sampling_context_t sampling_ctx;
static control_context_t control_ctx;

/* Business-specific typed connections, not generic string ports. */
static void sampling_set_output(sampling_context_t *ctx, efw_mailbox_t *output)
{
    ctx->output = output;
}

static void control_set_input(control_context_t *ctx, const efw_mailbox_t *input)
{
    ctx->input = input;
}

static efw_status_t sampling_poll(void *user)
{
    sampling_context_t *ctx = user;
    ++ctx->runs;
    ++ctx->value;
    return efw_mailbox_publish(ctx->output, &ctx->value, sizeof(ctx->value),
                                efw_platform_time_ms());
}

static efw_status_t control_poll(void *user)
{
    control_context_t *ctx = user;
    efw_status_t s = efw_mailbox_read(ctx->input, &ctx->latest, sizeof(ctx->latest),
                                      0, 0, 0);
    if (s != EFW_OK) return s;
    ++ctx->runs;
    ctx->simulated_led = ctx->latest >= 5u;
    printf("t=%3u ms  sample=%2u  simulated_led=%s\n",
           (unsigned)efw_platform_time_ms(), (unsigned)ctx->latest,
           ctx->simulated_led ? "ON" : "OFF");
    return EFW_OK;
}

static const efw_module_ops_t sampling_module = {
    .name = "sampling", .type = EFW_MODULE_SERVICE, .priority = 20u,
    .ctx = &sampling_ctx, .poll = sampling_poll,
    .config = { .period_ms = 10u }
};

static const efw_module_ops_t control_module = {
    .name = "control", .type = EFW_MODULE_APP,
    .ctx = &control_ctx, .poll = control_poll,
    .config = { .period_ms = 20u }
};

static efw_status_t app_setup(void)
{
    efw_status_t s = efw_app_prepare(&app, efw_platform_host_init);
    if (s != EFW_OK) return s;

    s = efw_mailbox_init(&samples, &sample_storage, sizeof(sample_storage));
    if (s != EFW_OK) return s;
    sampling_set_output(&sampling_ctx, &samples);
    control_set_input(&control_ctx, &samples);

    /* Deliberately add the consumer first: dependencies, not registration order,
     * determine which task executes first when both are due. */
    s = efw_app_add_module(&app, &control_module, &control_handle);
    if (s != EFW_OK) return s;
    s = efw_app_add_module(&app, &sampling_module, &sampling_handle);
    if (s != EFW_OK) return s;
    return efw_app_add_dependency(&app, control_handle, sampling_handle);
}

int main(void)
{
    efw_status_t s = app_setup();
    if (s == EFW_OK) s = efw_app_start(&app);
    if (s == EFW_OK) {
        /* Controlled Host time tests logic, not OS timer precision.
         * On hardware, the board clock advances independently of this loop. */
        for (uint32_t ms = 0u; ms <= 100u; ++ms) {
            efw_platform_host_set_time(ms, ms * 1000u);
            s = efw_app_step(&app);
            if (s != EFW_OK) break;
        }
    }
    {
        efw_status_t stop_status = efw_app_stop(&app);
        if (s == EFW_OK) s = stop_status;
    }
    if (s != EFW_OK) {
        fprintf(stderr, "Application failed: %d\n", (int)s);
        return 1;
    }
    if (sampling_ctx.runs != 11u || control_ctx.runs != 6u || control_ctx.latest != 11u ||
        efw_app_step(&app) != EFW_ERR_INVALID_STATE) {
        fprintf(stderr, "Unexpected periods, dependency order, or stop behavior\n");
        return 1;
    }
    puts("PASS: sampling=11, control=6, latest=11, stopped");
    return 0;
}
