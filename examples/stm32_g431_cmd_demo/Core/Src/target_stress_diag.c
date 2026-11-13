#include "target_stress_diag.h"

#include "main.h"

#include <limits.h>

#ifndef EFW_G431_LCD_DIAG
#define EFW_G431_LCD_DIAG 0
#endif

#if EFW_G431_LCD_DIAG

#define TARGET_STRESS_MAX_US 5000u
#define TARGET_STRESS_BUDGET_US 500u

static efw_g431_perf_t *g_stress_perf;
static volatile uint32_t g_stress_requested_us;
static volatile uint32_t g_stress_actual_cycles;
static volatile uint8_t g_stress_pending;
static volatile uint8_t g_stress_completed;

static bool target_stress_parse_u32(const char *text, uint32_t *value)
{
    uint32_t result = 0u;
    bool has_digit = false;

    if (!text || !value || *text == '\0') return false;
    while (*text != '\0') {
        uint32_t digit;

        if (*text < '0' || *text > '9') return false;
        digit = (uint32_t)(*text - '0');
        if (result > (UINT32_MAX - digit) / 10u) return false;
        result = result * 10u + digit;
        has_digit = true;
        ++text;
    }
    *value = result;
    return has_digit;
}

static efw_status_t target_stress_write_u32(efw_cmd_writer_t *writer,
                                            const char *label,
                                            uint32_t value)
{
    char digits[10];
    uint8_t count = 0u;
    efw_status_t status;

    status = efw_cmd_writer_puts(writer, label);
    if (status != EFW_OK) return status;
    do {
        digits[count++] = (char)('0' + (value % 10u));
        value /= 10u;
    } while (value != 0u);
    while (count != 0u) {
        --count;
        status = efw_cmd_writer_write(writer, &digits[count], 1u);
        if (status != EFW_OK) return status;
    }
    return EFW_OK;
}

static efw_status_t target_stress_task_fn(void *ctx)
{
    uint32_t requested_us;
    uint32_t duration_cycles;
    uint32_t start_cycles;

    EFW_UNUSED(ctx);
    if (g_stress_pending == 0u) return EFW_OK;

    requested_us = g_stress_requested_us;
    g_stress_pending = 0u;
    duration_cycles = (uint32_t)(((uint64_t)requested_us * SystemCoreClock) /
                                 1000000u);
    start_cycles = efw_g431_cycles();
    while ((uint32_t)(efw_g431_cycles() - start_cycles) < duration_cycles) {
        __NOP();
    }
    g_stress_actual_cycles = efw_g431_cycles() - start_cycles;
    g_stress_completed = 1u;
    return EFW_OK;
}

static const efw_scheduler_task_descriptor_t g_stress_task = {
    .name = "diag.stress.cpu",
    .fn = target_stress_task_fn,
    .ctx = 0,
    .config = {
        .period_ms = 1u,
        .deadline_ms = 1u,
        .budget_us = TARGET_STRESS_BUDGET_US,
        .criticality = EFW_SCHEDULER_CRITICALITY_BEST_EFFORT,
        .overrun_policy = EFW_SCHEDULER_OVERRUN_RECORD,
        .callback_failure_policy = EFW_SCHEDULER_CALLBACK_FAILURE_RECORD
    }
};

void target_stress_diag_bind(efw_g431_perf_t *perf)
{
    g_stress_perf = perf;
}

efw_status_t target_stress_diag_command(const efw_cmd_args_t *args,
                                        efw_cmd_writer_t *writer,
                                        void *user)
{
    uint32_t requested_us;
    efw_status_t status;

    EFW_UNUSED(user);
    if (!args || !writer || args->argc != 2u) return EFW_ERR_RANGE;
    if (!g_stress_perf || g_stress_perf->dwt_enabled == 0u) {
        return EFW_ERR_UNSUPPORTED;
    }
    if (g_stress_pending != 0u || g_stress_completed != 0u) {
        return EFW_ERR_BUSY;
    }
    if (!target_stress_parse_u32(args->argv[1], &requested_us) ||
        requested_us == 0u || requested_us > TARGET_STRESS_MAX_US) {
        return EFW_ERR_RANGE;
    }
    g_stress_requested_us = requested_us;
    g_stress_pending = 1u;
    status = target_stress_write_u32(writer, "stress.cpu PENDING us=", requested_us);
    if (status != EFW_OK) return status;
    return efw_cmd_writer_puts(writer, "\r\n");
}

const efw_scheduler_task_descriptor_t *target_stress_diag_task(void)
{
    return &g_stress_task;
}

bool target_stress_diag_has_result(void)
{
    return g_stress_completed != 0u;
}

efw_status_t target_stress_diag_report(efw_cmd_writer_t *writer)
{
    efw_status_t status;

    if (!writer) return EFW_ERR_INVALID;
    if (g_stress_completed == 0u) return EFW_ERR_NOT_READY;
    status = efw_cmd_writer_puts(writer, "stress.result state=COMPLETE");
    if (status == EFW_OK) {
        status = target_stress_write_u32(writer, " requested_us=", g_stress_requested_us);
    }
    if (status == EFW_OK) {
        status = target_stress_write_u32(writer, " actual_cycles=", g_stress_actual_cycles);
    }
    if (status == EFW_OK) status = efw_cmd_writer_puts(writer, "\r\n");
    if (status == EFW_OK) g_stress_completed = 0u;
    return status;
}

#else

void target_stress_diag_bind(efw_g431_perf_t *perf)
{
    EFW_UNUSED(perf);
}

efw_status_t target_stress_diag_command(const efw_cmd_args_t *args,
                                        efw_cmd_writer_t *writer,
                                        void *user)
{
    EFW_UNUSED(args);
    EFW_UNUSED(writer);
    EFW_UNUSED(user);
    return EFW_ERR_UNSUPPORTED;
}

const efw_scheduler_task_descriptor_t *target_stress_diag_task(void)
{
    return 0;
}

bool target_stress_diag_has_result(void)
{
    return false;
}

efw_status_t target_stress_diag_report(efw_cmd_writer_t *writer)
{
    EFW_UNUSED(writer);
    return EFW_ERR_UNSUPPORTED;
}

#endif
