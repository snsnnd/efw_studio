#include "main.h"

#include "efw_stm32_platform.h"
#include "target_perf.h"
#include "target_watchdog.h"
#ifdef EFW_G431_LITETUNE
#include "target_litetune.h"
#endif
#ifdef EFW_G431_WATCHDOG_TEST
#include "target_watchdog_test.h"
#endif
#ifdef EFW_G431_LCD_DIAG
#include "target_lcd_diag.h"
#include "target_stress_diag.h"
#endif

#include "efw/efw.h"
#include "efw/core/command.h"
#include "efw/core/lifecycle.h"
#include "efw/core/scheduler.h"
#include "efw/hal/hal.h"
#include "efw/hal/hal_adapter.h"
#include "efw/hal/async.h"
#include "efw/platform/platform.h"

#include <limits.h>
#include <stdint.h>
#include <string.h>

#define TARGET_RX_RING_CAPACITY 256u
#define TARGET_UART_TX_RING_CAPACITY 1536u
#define TARGET_CONSOLE_LINE_CAPACITY 160u
#define TARGET_CONSOLE_BURST 32u

ADC_HandleTypeDef hadc1;
DMA_HandleTypeDef hdma_adc1;
TIM_HandleTypeDef htim6;
UART_HandleTypeDef huart1;

static efw_g431_perf_t g_perf;

static efw_hal_uart_t g_uart1;
static efw_hal_adc_t g_adc1;
static efw_hal_timer_t g_timer6;

#ifndef EFW_G431_LITETUNE
static efw_hal_async_request_t g_adc_request;
static uint32_t g_adc_sample;
static volatile uint8_t g_adc_active;
#endif
static volatile uint32_t g_adc_start_cycles;

#ifndef EFW_G431_LITETUNE
static efw_hal_async_request_t g_timer_request;
static volatile uint8_t g_timer_active;
#endif
static volatile uint32_t g_timer_start_cycles;

#ifndef EFW_G431_LITETUNE
static efw_cmd_shell_t g_shell;
static char g_console_line[TARGET_CONSOLE_LINE_CAPACITY];

static uint8_t g_rx_ring[TARGET_RX_RING_CAPACITY];
static volatile uint32_t g_rx_arrival_cycles[TARGET_RX_RING_CAPACITY];
static volatile uint16_t g_rx_head;
static volatile uint16_t g_rx_tail;
static volatile uint8_t g_uart_rx_rearm_pending;

/* The command/control plane is a single main-context producer and the UART
 * interrupt is the consumer.  Keep the queue in the target application so
 * the generic HAL send API retains its existing ownership contract. */
static uint8_t g_uart_tx_ring[TARGET_UART_TX_RING_CAPACITY];
static volatile uint16_t g_uart_tx_head;
static volatile uint16_t g_uart_tx_tail;
static volatile uint16_t g_uart_tx_active_length;
static volatile uint8_t g_uart_tx_active;
static volatile uint8_t g_uart_tx_rearm_pending;
static volatile uint32_t g_uart_tx_overflow_count;
static volatile uint32_t g_uart_tx_error_count;
#endif
static uint8_t g_uart_rx_byte;

extern uint32_t _ebss;
extern uint32_t _estack;

#ifndef EFW_G431_LITETUNE
static efw_status_t target_uart_tx_write(const uint8_t *data, uint16_t length);
static uint16_t target_uart_tx_queued(void);
static void target_uart_tx_service(void);
#endif

static const efw_hal_async_ops_t g_adc_async_ops = {
    efw_hal_adc_async_start,
    efw_hal_adc_async_cancel
};

static const efw_hal_async_ops_t g_timer_async_ops = {
    efw_hal_timer_async_start,
    efw_hal_timer_async_cancel
};

static efw_status_t target_uart_read(void *ctx,
                                     void *buffer,
                                     uint16_t length,
                                     uint16_t *actual)
{
    efw_hal_uart_t *uart = (efw_hal_uart_t *)ctx;
    return efw_hal_uart_receive(uart, (uint8_t *)buffer, length, actual);
}

#ifndef EFW_G431_LITETUNE
static efw_status_t target_uart_write(void *ctx,
                                      const void *buffer,
                                      uint16_t length,
                                      uint16_t *actual)
{
    efw_status_t status;

    if (ctx != &g_uart1) return EFW_ERR_INVALID;
    status = target_uart_tx_write((const uint8_t *)buffer, length);
    if (actual) *actual = status == EFW_OK ? length : 0u;
    return status;
}

static efw_status_t target_cmd_write(void *ctx,
                                      const uint8_t *buffer,
                                      uint16_t length)
{
    if (ctx != &g_uart1) return EFW_ERR_INVALID;
    return target_uart_tx_write(buffer, length);
}
#endif

static efw_status_t target_adc_read(void *ctx,
                                    void *buffer,
                                    uint16_t length,
                                    uint16_t *actual)
{
    efw_hal_adc_t *adc = (efw_hal_adc_t *)ctx;
    uint16_t value;

    if (!buffer || length < sizeof(value) || !actual) return EFW_ERR_INVALID;
    value = efw_hal_adc_read(adc);
    *(uint16_t *)buffer = value;
    *actual = sizeof(value);
    return EFW_OK;
}

static const efw_hal_ops_t g_uart_ops = {
    .name = "uart1",
    .type = EFW_HAL_UART,
    .bus_id = 1u,
    .ctx = &g_uart1,
    .init = 0,
    .read = target_uart_read,
#ifdef EFW_G431_LITETUNE
    .write = 0,
#else
    .write = target_uart_write,
#endif
    .ioctl = 0,
    .async = 0
};

static const efw_hal_ops_t g_adc_ops = {
    .name = "adc1",
    .type = EFW_HAL_ADC,
    .bus_id = 1u,
    .ctx = &g_adc1,
    .init = 0,
    .read = target_adc_read,
    .write = 0,
    .ioctl = 0,
    .async = &g_adc_async_ops
};

static const efw_hal_ops_t g_timer_ops = {
    .name = "timer6",
    .type = EFW_HAL_TIMER,
    .bus_id = 6u,
    .ctx = &g_timer6,
    .init = 0,
    .read = 0,
    .write = 0,
    .ioctl = 0,
    .async = &g_timer_async_ops
};

#ifndef EFW_G431_LITETUNE
static const char *target_hal_type_name(efw_hal_type_t type)
{
    switch (type) {
    case EFW_HAL_GPIO: return "gpio";
    case EFW_HAL_I2C: return "i2c";
    case EFW_HAL_SPI: return "spi";
    case EFW_HAL_UART: return "uart";
    case EFW_HAL_TIMER: return "timer";
    case EFW_HAL_PWM: return "pwm";
    case EFW_HAL_ADC: return "adc";
    case EFW_HAL_CUSTOM: return "custom";
    default: return "unknown";
    }
}

static const char *target_async_state_name(efw_hal_async_state_t state)
{
    switch (state) {
    case EFW_HAL_ASYNC_IDLE: return "IDLE";
    case EFW_HAL_ASYNC_PENDING: return "PENDING";
    case EFW_HAL_ASYNC_COMPLETE: return "COMPLETE";
    case EFW_HAL_ASYNC_ERROR: return "ERROR";
    case EFW_HAL_ASYNC_CANCELED: return "CANCELED";
    default: return "UNKNOWN";
    }
}

static efw_status_t target_writer_u32(efw_cmd_writer_t *writer,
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

static efw_status_t target_writer_i32(efw_cmd_writer_t *writer,
                                      const char *label,
                                      efw_status_t value)
{
    int32_t signed_value = (int32_t)value;
    uint32_t magnitude;
    efw_status_t status;

    status = efw_cmd_writer_puts(writer, label);
    if (status != EFW_OK) return status;
    if (signed_value < 0) {
        status = efw_cmd_writer_puts(writer, "-");
        if (status != EFW_OK) return status;
        magnitude = (uint32_t)(-signed_value);
    } else {
        magnitude = (uint32_t)signed_value;
    }
    return target_writer_u32(writer, "", magnitude);
}

static efw_status_t target_writer_u32_line(efw_cmd_writer_t *writer,
                                           const char *label,
                                           uint32_t value)
{
    efw_status_t status = target_writer_u32(writer, label, value);
    if (status != EFW_OK) return status;
    return efw_cmd_writer_puts(writer, "\r\n");
}

static bool target_parse_u32(const char *text, uint32_t *value)
{
    uint32_t result = 0u;
    uint8_t base = 10u;
    uint8_t digit;
    bool has_digit = false;

    if (!text || !value || *text == '\0') return false;
    if (text[0] == '0' && (text[1] == 'x' || text[1] == 'X')) {
        text += 2;
        base = 16u;
    }
    while (*text != '\0') {
        if (*text >= '0' && *text <= '9') {
            digit = (uint8_t)(*text - '0');
        } else if (base == 16u && *text >= 'a' && *text <= 'f') {
            digit = (uint8_t)(*text - 'a' + 10);
        } else if (base == 16u && *text >= 'A' && *text <= 'F') {
            digit = (uint8_t)(*text - 'A' + 10);
        } else {
            return false;
        }
        if (digit >= base || result > (UINT32_MAX - digit) / base) return false;
        result = result * base + digit;
        has_digit = true;
        ++text;
    }
    *value = result;
    return has_digit;
}

static efw_status_t target_uart_puts(const char *text)
{
    size_t length;

    if (!text) return EFW_ERR_INVALID;
    length = strlen(text);
    if (length > UINT16_MAX) return EFW_ERR_RANGE;
    return target_uart_tx_write((const uint8_t *)text, (uint16_t)length);
}

static efw_status_t target_uart_u32(const char *label, uint32_t value)
{
    char digits[10];
    uint8_t count = 0u;
    efw_status_t status;

    status = target_uart_puts(label);
    if (status != EFW_OK) return status;
    do {
        digits[count++] = (char)('0' + (value % 10u));
        value /= 10u;
    } while (value != 0u);
    while (count != 0u) {
        --count;
        status = target_uart_tx_write((const uint8_t *)&digits[count], 1u);
        if (status != EFW_OK) return status;
    }
    return EFW_OK;
}

typedef struct {
    efw_cmd_writer_t *writer;
    efw_status_t status;
} target_hal_list_context_t;

static void target_hal_list_callback(const efw_hal_ops_t *ops, void *opaque)
{
    target_hal_list_context_t *context = (target_hal_list_context_t *)opaque;

    if (!ops || !context || context->status != EFW_OK) return;
    context->status = efw_cmd_writer_puts(context->writer, "hal ");
    if (context->status == EFW_OK) context->status = efw_cmd_writer_puts(context->writer, ops->name);
    if (context->status == EFW_OK) context->status = efw_cmd_writer_puts(context->writer, " type=");
    if (context->status == EFW_OK) context->status = efw_cmd_writer_puts(context->writer, target_hal_type_name(ops->type));
    if (context->status == EFW_OK) context->status = efw_cmd_writer_puts(context->writer, " bus=");
    if (context->status == EFW_OK) context->status = target_writer_u32(context->writer, "", ops->bus_id);
    if (context->status == EFW_OK) context->status = efw_cmd_writer_puts(context->writer, "\r\n");
}

static efw_status_t command_hal_list(const efw_cmd_args_t *args,
                                     efw_cmd_writer_t *writer,
                                     void *user)
{
    target_hal_list_context_t context;

    EFW_UNUSED(user);
    if (!args || !writer || args->argc != 1u) return EFW_ERR_RANGE;
    context.writer = writer;
    context.status = EFW_OK;
    efw_hal_enumerate(target_hal_list_callback, &context);
    return context.status;
}

static efw_status_t command_adc_read(const efw_cmd_args_t *args,
                                     efw_cmd_writer_t *writer,
                                     void *user)
{
    efw_status_t status;

    EFW_UNUSED(user);
    if (!args || !writer || args->argc != 1u) return EFW_ERR_RANGE;
    if (g_adc_active || efw_hal_async_get_state(&g_adc_request) == EFW_HAL_ASYNC_PENDING) {
        return EFW_ERR_BUSY;
    }
    status = efw_hal_async_request_init(&g_adc_request,
                                        EFW_HAL_ASYNC_READ,
                                        &g_adc_sample,
                                        sizeof(g_adc_sample),
                                        0xADC10001u);
    if (status != EFW_OK) return status;
    g_adc_start_cycles = efw_g431_cycles();
    g_adc_active = 1u;
    status = efw_hal_async_start("adc1", &g_adc_request);
    if (status != EFW_OK) {
        g_adc_active = 0u;
        return status;
    }
    return efw_cmd_writer_puts(writer, "adc.read PENDING\r\n");
}

static efw_status_t target_timer_set_period(uint32_t period_us)
{
    if (period_us == 0u || period_us > 65536u) return EFW_ERR_RANGE;
    if (HAL_TIM_Base_Stop_IT(&htim6) != HAL_OK) return EFW_ERR_IO;
    __HAL_TIM_SET_AUTORELOAD(&htim6, period_us - 1u);
    __HAL_TIM_SET_COUNTER(&htim6, 0u);
    g_timer6.period_us = period_us;
    return EFW_OK;
}

static efw_status_t command_timer_arm(const efw_cmd_args_t *args,
                                      efw_cmd_writer_t *writer,
                                      void *user)
{
    uint32_t period_us;
    efw_status_t status;

    EFW_UNUSED(user);
    if (!args || !writer || args->argc != 2u) return EFW_ERR_RANGE;
    if (!target_parse_u32(args->argv[1], &period_us)) return EFW_ERR_RANGE;
    if (g_timer_active || efw_hal_async_get_state(&g_timer_request) == EFW_HAL_ASYNC_PENDING) {
        return EFW_ERR_BUSY;
    }
    status = target_timer_set_period(period_us);
    if (status != EFW_OK) return status;
    status = efw_hal_async_request_init(&g_timer_request,
                                        EFW_HAL_ASYNC_READ,
                                        0,
                                        0u,
                                        0x71A60001u);
    if (status != EFW_OK) return status;
    g_timer_start_cycles = efw_g431_cycles();
    g_timer_active = 1u;
    status = efw_hal_async_start("timer6", &g_timer_request);
    if (status != EFW_OK) {
        g_timer_active = 0u;
        return status;
    }
    status = efw_cmd_writer_puts(writer, "timer.arm PENDING us=");
    if (status != EFW_OK) return status;
    status = target_writer_u32(writer, "", period_us);
    if (status != EFW_OK) return status;
    return efw_cmd_writer_puts(writer, "\r\n");
}

static efw_status_t command_timer_status(const efw_cmd_args_t *args,
                                         efw_cmd_writer_t *writer,
                                         void *user)
{
    efw_hal_async_state_t state;
    efw_status_t status;

    EFW_UNUSED(user);
    if (!args || !writer || args->argc != 1u) return EFW_ERR_RANGE;
    state = efw_hal_async_get_state(&g_timer_request);
    status = efw_cmd_writer_puts(writer, "timer6 state=");
    if (status != EFW_OK) return status;
    status = efw_cmd_writer_puts(writer, target_async_state_name(state));
    if (status != EFW_OK) return status;
    status = target_writer_u32(writer, " period_us=", g_timer6.period_us);
    if (status != EFW_OK) return status;
    status = target_writer_i32(writer, " result=", efw_hal_async_get_result(&g_timer_request));
    if (status != EFW_OK) return status;
    return efw_cmd_writer_puts(writer, "\r\n");
}

#ifdef EFW_G431_LCD_DIAG
#define TARGET_DIAG_TX_BURST_MAX 1535u

typedef enum {
    TARGET_DIAG_ASYNC_ADC = 0,
    TARGET_DIAG_ASYNC_TIMER
} target_diag_async_kind_t;

typedef struct {
    const char *hal_name;
    const char *result;
    efw_hal_async_request_t *request;
    volatile uint8_t *active;
    target_diag_async_kind_t kind;
    uint8_t inject_error;
} target_diag_async_case_t;

static efw_status_t command_diag_async_action(const efw_cmd_args_t *args,
                                              efw_cmd_writer_t *writer,
                                              void *user)
{
    const target_diag_async_case_t *test_case =
        (const target_diag_async_case_t *)user;
    efw_hal_async_state_t state;
    efw_status_t status;

    if (!args || !writer || !test_case || args->argc != 1u) return EFW_ERR_RANGE;
    state = efw_hal_async_get_state(test_case->request);
    if (*test_case->active == 0u || state != EFW_HAL_ASYNC_PENDING) {
        return EFW_ERR_NOT_READY;
    }

    if (test_case->inject_error != 0u) {
        if (test_case->kind == TARGET_DIAG_ASYNC_ADC) {
            if (HAL_ADC_Stop_DMA(&hadc1) != HAL_OK) return EFW_ERR_IO;
            efw_hal_adc_dma_error(&g_adc1);
            if (efw_hal_async_get_state(test_case->request) != EFW_HAL_ASYNC_ERROR) {
                return EFW_ERR_INVALID_STATE;
            }
            if (g_perf.adc_error_count != UINT32_MAX) ++g_perf.adc_error_count;
        } else {
            if (HAL_TIM_Base_Stop_IT(&htim6) != HAL_OK) return EFW_ERR_IO;
            efw_hal_timer_async_error(&g_timer6);
            if (efw_hal_async_get_state(test_case->request) != EFW_HAL_ASYNC_ERROR) {
                return EFW_ERR_INVALID_STATE;
            }
            if (g_perf.timer_error_count != UINT32_MAX) ++g_perf.timer_error_count;
        }
        status = EFW_OK;
    } else {
        status = efw_hal_async_cancel(test_case->hal_name, test_case->request);
    }
    if (status != EFW_OK) return status;
    return efw_cmd_writer_puts(writer, test_case->result);
}

static efw_status_t command_diag_tx_burst(const efw_cmd_args_t *args,
                                          efw_cmd_writer_t *writer,
                                          void *user)
{
    uint32_t count;
    uint32_t i;
    uint8_t marker = (uint8_t)'X';
    efw_status_t status;

    EFW_UNUSED(user);
    if (!args || !writer || args->argc != 2u) return EFW_ERR_RANGE;
    if (!target_parse_u32(args->argv[1], &count) ||
        count == 0u || count > TARGET_DIAG_TX_BURST_MAX) {
        return EFW_ERR_RANGE;
    }
    for (i = 0u; i < count; ++i) {
        status = efw_cmd_writer_write(writer, &marker, 1u);
        if (status != EFW_OK) return status;
    }
    return efw_cmd_writer_puts(writer, "\r\n");
}

static const target_diag_async_case_t g_diag_adc_cancel = {
    "adc1", "diag.adc.cancel requested\r\n", &g_adc_request,
    &g_adc_active, TARGET_DIAG_ASYNC_ADC, 0u
};
static const target_diag_async_case_t g_diag_adc_error = {
    "adc1", "diag.adc.error injected\r\n", &g_adc_request,
    &g_adc_active, TARGET_DIAG_ASYNC_ADC, 1u
};
static const target_diag_async_case_t g_diag_timer_cancel = {
    "timer6", "diag.timer.cancel requested\r\n", &g_timer_request,
    &g_timer_active, TARGET_DIAG_ASYNC_TIMER, 0u
};
static const target_diag_async_case_t g_diag_timer_error = {
    "timer6", "diag.timer.error injected\r\n", &g_timer_request,
    &g_timer_active, TARGET_DIAG_ASYNC_TIMER, 1u
};
#endif

static efw_status_t command_perf(const efw_cmd_args_t *args,
                                 efw_cmd_writer_t *writer,
                                 void *user)
{
    const efw_scheduler_slot_t *slot = 0;
    efw_status_t status;
    uint32_t command_min;
    uint32_t rx_min;
    uint32_t rx_latency_min;
    uint32_t queue_latency_min;

    EFW_UNUSED(user);
    if (!args || !writer || args->argc != 1u) return EFW_ERR_RANGE;
    command_min = g_perf.command_count == 0u ? 0u : g_perf.command_min_cycles;
    rx_min = g_perf.rx_irq_count == 0u ? 0u : g_perf.rx_irq_min_cycles;
    rx_latency_min = g_perf.rx_irq_latency_count == 0u ?
        0u : g_perf.rx_irq_latency_min_cycles;
    queue_latency_min = g_perf.queue_latency_count == 0u ?
        0u : g_perf.queue_latency_min_cycles;

    status = efw_cmd_writer_puts(writer, "dwt=");
    if (status != EFW_OK) return status;
    status = target_writer_u32(writer, "", g_perf.dwt_enabled);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, " core_hz=", g_perf.core_hz);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "cmd.count=", g_perf.command_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "cmd.min_cycles=", command_min);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "cmd.max_cycles=", g_perf.command_max_cycles);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "cmd.p95_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_COMMAND, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "cmd.p99_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_COMMAND, 99u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.count=", g_perf.rx_irq_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.min_cycles=", rx_min);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.max_cycles=", g_perf.rx_irq_max_cycles);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "rx.p95_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_RX_IRQ, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "rx.p99_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_RX_IRQ, 99u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.overflow=", g_perf.rx_overflow_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.error=", g_perf.rx_error_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "tx.queued=", target_uart_tx_queued());
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "tx.overflow=", g_uart_tx_overflow_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "tx.error=", g_uart_tx_error_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "watchdog.active=",
                                    target_watchdog_is_active());
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "watchdog.reset_flags=",
                                    target_watchdog_reset_flags());
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "watchdog.feed_count=",
                                    target_watchdog_feed_count());
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "fault.history_count=",
                                    target_watchdog_history_count());
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "fault.last_flags=",
                                    target_watchdog_last_fault_flags());
    if (status != EFW_OK) return status;
    status = target_writer_i32(writer, "fault.last_status=",
                               target_watchdog_last_fault_status());
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "fault.last_task_hash=",
                                     target_watchdog_last_task_hash());
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "safe.count=",
                                    g_efw_g431_safe_state.count);
    if (status != EFW_OK) return status;
    status = target_writer_i32(writer, "safe.last_status=",
                               g_efw_g431_safe_state.last_status);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "safe.tim6.cr1=",
                                    g_efw_g431_safe_state.tim6_cr1);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "safe.adc1.cr=",
                                    g_efw_g431_safe_state.adc1_cr);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "safe.dma1_ch1.ccr=",
                                    g_efw_g431_safe_state.dma1_ch1_ccr);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "safe.tim6_irq_enabled=",
                                    g_efw_g431_safe_state.tim6_irq_enabled);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "safe.dma1_ch1_irq_enabled=",
                                    g_efw_g431_safe_state.dma1_ch1_irq_enabled);
    if (status != EFW_OK) return status;
    status = efw_cmd_writer_puts(writer, "\r\n");
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.latency.count=", g_perf.rx_irq_latency_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.latency.min_cycles=", rx_latency_min);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "rx.latency.max_cycles=", g_perf.rx_irq_latency_max_cycles);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "rx.latency.p95_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_RX_IRQ_LATENCY, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "rx.latency.p99_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_RX_IRQ_LATENCY, 99u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "queue.latency.count=", g_perf.queue_latency_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "queue.latency.min_cycles=", queue_latency_min);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "queue.latency.max_cycles=", g_perf.queue_latency_max_cycles);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "queue.latency.p95_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_QUEUE_LATENCY, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "queue.latency.p99_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_QUEUE_LATENCY, 99u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "critical.max_cycles=", g_perf.critical_max_cycles);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "critical.p95_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_CRITICAL_SECTION, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "critical.p99_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_CRITICAL_SECTION, 99u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "adc.complete=", g_perf.adc_complete_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "adc.error=", g_perf.adc_error_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "adc.max_cycles=", g_perf.adc_max_cycles);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "adc.p95_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_ADC, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "adc.p99_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_ADC, 99u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "timer.complete=", g_perf.timer_complete_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "timer.error=", g_perf.timer_error_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "timer.max_cycles=", g_perf.timer_max_cycles);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "timer.p95_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_TIMER, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "timer.p99_cycles=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_TIMER, 99u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "stack.samples=", g_perf.stack_sample_count);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "stack.high_water_bytes=",
                                    g_perf.stack_high_water_bytes);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(writer, "stack.capacity_bytes=",
                                    g_perf.stack_capacity_bytes);
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "stack.p95_bytes=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_STACK_HIGH_WATER, 95u));
    if (status != EFW_OK) return status;
    status = target_writer_u32_line(
        writer, "stack.p99_bytes=",
        efw_g431_perf_percentile(&g_perf, EFW_G431_PERF_STACK_HIGH_WATER, 99u));
    if (status != EFW_OK) return status;

    if (efw_scheduler_get("console.service", &slot) == EFW_OK) {
        status = target_writer_u32_line(writer, "scheduler.run_count=", slot->run_count);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "scheduler.max_runtime_us=", slot->max_runtime_us);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "scheduler.max_runtime_cycles=",
                                        slot->max_runtime_cycles);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "scheduler.max_jitter_ms=",
                                        slot->max_jitter_ms);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "scheduler.max_start_lateness_ms=",
                                        slot->max_start_lateness_ms);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "scheduler.missed_releases=",
                                        slot->missed_releases);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "scheduler.deadline_miss=", slot->deadline_miss_count);
        if (status != EFW_OK) return status;
    }
#ifdef EFW_G431_LCD_DIAG
    if (efw_scheduler_get("diag.stress.cpu", &slot) == EFW_OK) {
        status = target_writer_u32_line(writer, "stress.run_count=", slot->run_count);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "stress.overrun=", slot->overrun_count);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "stress.deadline_miss=",
                                        slot->deadline_miss_count);
        if (status != EFW_OK) return status;
        status = target_writer_u32_line(writer, "stress.max_runtime_us=",
                                        slot->max_runtime_us);
        if (status != EFW_OK) return status;
    }
#endif
    return EFW_OK;
}

static const efw_cmd_descriptor_t g_commands[] = {
    { "hal.list", "list registered HAL instances", command_hal_list, 0 },
    { "adc.read", "start one safe ADC DMA sample", command_adc_read, 0 },
    { "timer.arm", "arm TIM6 one-shot: timer.arm <microseconds>", command_timer_arm, 0 },
    { "timer.status", "show TIM6 async state", command_timer_status, 0 },
    { "perf", "show bounded DWT, latency, stack, and scheduler counters", command_perf, 0 }
#ifdef EFW_G431_LCD_DIAG
    , { "stress.cpu", "bounded CPU load: stress.cpu <microseconds>",
        target_stress_diag_command, 0 }
    , { "diag.adc.cancel", "cancel an active ADC diagnostic request",
        command_diag_async_action, (void *)&g_diag_adc_cancel }
    , { "diag.adc.error", "inject a bounded ADC diagnostic error",
        command_diag_async_action, (void *)&g_diag_adc_error }
    , { "diag.timer.cancel", "cancel an active TIM6 diagnostic request",
        command_diag_async_action, (void *)&g_diag_timer_cancel }
    , { "diag.timer.error", "inject a bounded TIM6 diagnostic error",
        command_diag_async_action, (void *)&g_diag_timer_error }
    , { "diag.tx.burst", "bounded TX burst: diag.tx.burst <bytes>",
        command_diag_tx_burst, 0 }
#endif
};
#endif /* !EFW_G431_LITETUNE */

#ifndef EFW_G431_LITETUNE
static bool target_rx_pop(uint8_t *value, uint32_t *arrival_cycles)
{
    uint16_t tail = g_rx_tail;

    if (tail == g_rx_head || !value || !arrival_cycles) return false;
    __DMB();
    *value = g_rx_ring[tail];
    *arrival_cycles = g_rx_arrival_cycles[tail];
    __DMB();
    g_rx_tail = (uint16_t)((tail + 1u) & (TARGET_RX_RING_CAPACITY - 1u));
    return true;
}

static void target_rx_push(uint8_t value, uint32_t arrival_cycles)
{
    uint16_t head = g_rx_head;
    uint16_t next = (uint16_t)((head + 1u) & (TARGET_RX_RING_CAPACITY - 1u));

    if (next == g_rx_tail) {
        ++g_perf.rx_overflow_count;
        return;
    }
    g_rx_ring[head] = value;
    g_rx_arrival_cycles[head] = arrival_cycles;
    __DMB();
    g_rx_head = next;
}

static uint16_t target_uart_tx_advance(uint16_t index, uint16_t amount)
{
    index = (uint16_t)(index + amount);
    if (index >= TARGET_UART_TX_RING_CAPACITY) {
        index = (uint16_t)(index - TARGET_UART_TX_RING_CAPACITY);
    }
    return index;
}

static uint16_t target_uart_tx_queued(void)
{
    uint16_t head = g_uart_tx_head;
    uint16_t tail = g_uart_tx_tail;

    return head >= tail ? (uint16_t)(head - tail) :
        (uint16_t)(TARGET_UART_TX_RING_CAPACITY - tail + head);
}

static void target_uart_tx_kick(void)
{
    uint16_t head;
    uint16_t tail;
    uint16_t length;
    HAL_StatusTypeDef status;

    if (g_uart_tx_rearm_pending != 0u || g_uart_tx_active != 0u) return;
    tail = g_uart_tx_tail;
    head = g_uart_tx_head;
    if (tail == head) return;

    length = head > tail ? (uint16_t)(head - tail) :
        (uint16_t)(TARGET_UART_TX_RING_CAPACITY - tail);
    g_uart_tx_active_length = length;
    __DMB();
    g_uart_tx_active = 1u;
    status = HAL_UART_Transmit_IT(&huart1, &g_uart_tx_ring[tail], length);
    if (status == HAL_OK) return;

    g_uart_tx_active = 0u;
    g_uart_tx_active_length = 0u;
    if (g_uart_tx_error_count != UINT32_MAX) ++g_uart_tx_error_count;
    if (status != HAL_BUSY) {
        g_uart_tx_tail = target_uart_tx_advance(tail, length);
    }
}

static efw_status_t target_uart_tx_write(const uint8_t *data, uint16_t length)
{
    uint16_t head;
    uint16_t tail;
    uint16_t queued;
    uint16_t first;

    if (!data && length != 0u) return EFW_ERR_INVALID;
    if (length == 0u) return EFW_OK;

    head = g_uart_tx_head;
    tail = g_uart_tx_tail;
    queued = head >= tail ? (uint16_t)(head - tail) :
        (uint16_t)(TARGET_UART_TX_RING_CAPACITY - tail + head);
    if (length > (uint16_t)(TARGET_UART_TX_RING_CAPACITY - 1u - queued)) {
        if (g_uart_tx_overflow_count != UINT32_MAX) ++g_uart_tx_overflow_count;
        return EFW_ERR_BUSY;
    }

    first = (uint16_t)(TARGET_UART_TX_RING_CAPACITY - head);
    if (first > length) first = length;
    memcpy(&g_uart_tx_ring[head], data, first);
    if (length > first) {
        memcpy(g_uart_tx_ring, &data[first], (size_t)(length - first));
    }
    __DMB();
    g_uart_tx_head = target_uart_tx_advance(head, length);
    target_uart_tx_service();
    return EFW_OK;
}

static void target_uart_tx_service(void)
{
    if (g_uart_tx_rearm_pending != 0u) {
        if (huart1.gState == HAL_UART_STATE_BUSY_TX &&
            HAL_UART_AbortTransmit(&huart1) != HAL_OK) {
            return;
        }
        if (g_uart_tx_active != 0u) {
            g_uart_tx_tail = target_uart_tx_advance(
                g_uart_tx_tail, g_uart_tx_active_length);
            g_uart_tx_active_length = 0u;
            g_uart_tx_active = 0u;
            if (g_uart_tx_error_count != UINT32_MAX) ++g_uart_tx_error_count;
        }
        g_uart_tx_rearm_pending = 0u;
    }
    target_uart_tx_kick();
}

static void target_uart_service_rx_rearm(void)
{
    if (g_uart_rx_rearm_pending == 0u) return;

    /* Recover outside the UART ISR.  A receive error can leave the HAL
     * receive state and RxISR pointer out of sync; aborting first clears the
     * stale state and any latched RX error before installing a fresh one-byte
     * interrupt receive. */
    if (HAL_UART_AbortReceive(&huart1) != HAL_OK) return;
    if (HAL_UART_Receive_IT(&huart1, &g_uart_rx_byte, 1u) == HAL_OK) {
        g_uart_rx_rearm_pending = 0u;
    }
}
#endif /* !EFW_G431_LITETUNE */

#ifndef EFW_G431_LITETUNE
static void target_report_async_results(void)
{
    efw_hal_async_state_t state;
#ifdef EFW_G431_LCD_DIAG
    efw_cmd_writer_t writer;
#endif

    if (g_adc_active) {
        state = efw_hal_async_get_state(&g_adc_request);
        if (state != EFW_HAL_ASYNC_PENDING) {
            (void)target_uart_puts("adc.result state=");
            (void)target_uart_puts(target_async_state_name(state));
            (void)target_uart_u32(" sample=", g_adc_sample);
            (void)target_uart_u32(" actual=", efw_hal_async_get_actual(&g_adc_request));
            (void)target_uart_puts("\r\n");
            g_adc_active = 0u;
        }
    }

    if (g_timer_active) {
        state = efw_hal_async_get_state(&g_timer_request);
        if (state != EFW_HAL_ASYNC_PENDING) {
            (void)target_uart_puts("timer.result state=");
            (void)target_uart_puts(target_async_state_name(state));
            (void)target_uart_u32(" period_us=", g_timer6.period_us);
            (void)target_uart_u32(" actual=", efw_hal_async_get_actual(&g_timer_request));
            (void)target_uart_puts("\r\n");
            g_timer_active = 0u;
        }
    }
#ifdef EFW_G431_LCD_DIAG
    if (target_stress_diag_has_result()) {
        writer.write = target_cmd_write;
        writer.user = &g_uart1;
        writer.status = EFW_OK;
        (void)target_stress_diag_report(&writer);
    }
#endif
}
#endif /* !EFW_G431_LITETUNE */

static void target_sample_stack(void);

#ifndef EFW_G431_LITETUNE
static efw_status_t target_console_task(void *ctx)
{
    uint8_t bytes[TARGET_CONSOLE_BURST];
    uint16_t count = 0u;
    uint32_t start_cycles;
    uint32_t arrival_cycles;

    EFW_UNUSED(ctx);
    target_sample_stack();
    while (count < sizeof(bytes) &&
           target_rx_pop(&bytes[count], &arrival_cycles)) {
        efw_g431_perf_record_queue_latency(&g_perf,
                                           efw_g431_cycles() - arrival_cycles);
        ++count;
    }
    if (count != 0u) {
        start_cycles = efw_g431_cycles();
        (void)efw_cmd_feed(&g_shell, bytes, count);
        efw_g431_perf_record_command(&g_perf, efw_g431_cycles() - start_cycles);
    }
    target_report_async_results();
    return EFW_OK;
}
#endif /* !EFW_G431_LITETUNE */

static void target_sample_stack(void)
{
    uintptr_t stack_bottom = (uintptr_t)&_ebss;
    uintptr_t stack_top = (uintptr_t)&_estack;
    uintptr_t main_sp = (uintptr_t)__get_MSP();

    if (stack_bottom <= main_sp && main_sp <= stack_top) {
        efw_g431_perf_record_stack_high_water(
            &g_perf,
            (uint32_t)(stack_top - main_sp),
            (uint32_t)(stack_top - stack_bottom));
    }
}

static uint32_t target_time_ms(void *user)
{
    EFW_UNUSED(user);
    return HAL_GetTick();
}

static uint32_t target_time_us(void *user)
{
    EFW_UNUSED(user);
    return efw_hal_get_time_us();
}

#ifndef EFW_G431_LITETUNE
static const efw_scheduler_task_descriptor_t g_console_task = {
    .name = "console.service",
    .fn = target_console_task,
    .ctx = 0,
    .config = {
        .period_ms = 1u,
        .deadline_ms = 0u,
        .budget_us = 0u,
        .criticality = EFW_SCHEDULER_CRITICALITY_BEST_EFFORT,
        .overrun_policy = EFW_SCHEDULER_OVERRUN_RECORD,
        .callback_failure_policy = EFW_SCHEDULER_CALLBACK_FAILURE_RECORD
    }
};
#endif /* !EFW_G431_LITETUNE */

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
    uint32_t start_cycles;

    if (huart != &huart1) return;
    start_cycles = efw_g431_cycles();
#ifdef EFW_G431_LITETUNE
    target_litetune_rx_byte(g_uart_rx_byte);
#else
    target_rx_push(g_uart_rx_byte, start_cycles);
#endif
    if (HAL_UART_Receive_IT(&huart1, &g_uart_rx_byte, 1u) != HAL_OK) {
        ++g_perf.rx_error_count;
#ifndef EFW_G431_LITETUNE
        g_uart_rx_rearm_pending = 1u;
#endif
    } else {
#ifndef EFW_G431_LITETUNE
        g_uart_rx_rearm_pending = 0u;
#endif
    }
    efw_g431_perf_record_rx_irq(&g_perf, efw_g431_cycles() - start_cycles);
}

void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart)
{
    if (huart != &huart1) return;
#ifdef EFW_G431_LITETUNE
    target_litetune_tx_complete();
#else
    if (g_uart_tx_active != 0u) {
        g_uart_tx_tail = target_uart_tx_advance(
            g_uart_tx_tail, g_uart_tx_active_length);
        g_uart_tx_active_length = 0u;
        g_uart_tx_active = 0u;
    }
    target_uart_tx_kick();
#endif
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
    if (huart != &huart1) return;
#ifdef EFW_G431_LITETUNE
    target_litetune_tx_error();
#else
    ++g_perf.rx_error_count;
    g_uart_rx_rearm_pending = 1u;
    if (g_uart_tx_active != 0u) g_uart_tx_rearm_pending = 1u;
#endif
}

void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc)
{
    if (hadc != &hadc1) return;
    efw_g431_perf_record_adc(&g_perf, efw_g431_cycles() - g_adc_start_cycles);
    efw_hal_adc_dma_complete(&g_adc1);
}

void HAL_ADC_ErrorCallback(ADC_HandleTypeDef *hadc)
{
    if (hadc != &hadc1) return;
    ++g_perf.adc_error_count;
    efw_hal_adc_dma_error(&g_adc1);
}

void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
    if (htim != &htim6) return;
    efw_g431_perf_record_timer(&g_perf, efw_g431_cycles() - g_timer_start_cycles);
    efw_hal_timer_async_complete(&g_timer6);
}

void SystemClock_Config(void)
{
    RCC_OscInitTypeDef osc = {0};
    RCC_ClkInitTypeDef clock = {0};
    RCC_PeriphCLKInitTypeDef peripheral = {0};

    if (HAL_PWREx_ControlVoltageScaling(PWR_REGULATOR_VOLTAGE_SCALE1_BOOST) != HAL_OK) {
        Error_Handler();
    }
    osc.OscillatorType = RCC_OSCILLATORTYPE_HSE;
    osc.HSEState = RCC_HSE_ON;
    osc.PLL.PLLState = RCC_PLL_ON;
    osc.PLL.PLLSource = RCC_PLLSOURCE_HSE;
    osc.PLL.PLLM = RCC_PLLM_DIV6;
    osc.PLL.PLLN = 85u;
    osc.PLL.PLLP = RCC_PLLP_DIV2;
    osc.PLL.PLLQ = RCC_PLLQ_DIV2;
    osc.PLL.PLLR = RCC_PLLR_DIV2;
    if (HAL_RCC_OscConfig(&osc) != HAL_OK) Error_Handler();

    clock.ClockType = RCC_CLOCKTYPE_HCLK | RCC_CLOCKTYPE_SYSCLK |
                      RCC_CLOCKTYPE_PCLK1 | RCC_CLOCKTYPE_PCLK2;
    clock.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
    clock.AHBCLKDivider = RCC_SYSCLK_DIV1;
    clock.APB1CLKDivider = RCC_HCLK_DIV1;
    clock.APB2CLKDivider = RCC_HCLK_DIV1;
    if (HAL_RCC_ClockConfig(&clock, FLASH_LATENCY_8) != HAL_OK) Error_Handler();

    peripheral.PeriphClockSelection = RCC_PERIPHCLK_USART1 | RCC_PERIPHCLK_ADC12;
    peripheral.Usart1ClockSelection = RCC_USART1CLKSOURCE_PCLK2;
    peripheral.Adc12ClockSelection = RCC_ADC12CLKSOURCE_SYSCLK;
    if (HAL_RCCEx_PeriphCLKConfig(&peripheral) != HAL_OK) Error_Handler();
}

void MX_DMA_Init(void)
{
    __HAL_RCC_DMAMUX1_CLK_ENABLE();
    __HAL_RCC_DMA1_CLK_ENABLE();
}

void MX_ADC1_Init(void)
{
    ADC_MultiModeTypeDef multimode = {0};
    ADC_ChannelConfTypeDef channel = {0};

    hadc1.Instance = ADC1;
    hadc1.Init.ClockPrescaler = ADC_CLOCK_ASYNC_DIV1;
    hadc1.Init.Resolution = ADC_RESOLUTION_12B;
    hadc1.Init.DataAlign = ADC_DATAALIGN_RIGHT;
    hadc1.Init.GainCompensation = 0u;
    hadc1.Init.ScanConvMode = ADC_SCAN_DISABLE;
    hadc1.Init.EOCSelection = ADC_EOC_SINGLE_CONV;
    hadc1.Init.LowPowerAutoWait = DISABLE;
    hadc1.Init.ContinuousConvMode = DISABLE;
    hadc1.Init.NbrOfConversion = 1u;
    hadc1.Init.DiscontinuousConvMode = DISABLE;
    hadc1.Init.ExternalTrigConv = ADC_SOFTWARE_START;
    hadc1.Init.ExternalTrigConvEdge = ADC_EXTERNALTRIGCONVEDGE_NONE;
    hadc1.Init.DMAContinuousRequests = DISABLE;
    hadc1.Init.Overrun = ADC_OVR_DATA_PRESERVED;
    hadc1.Init.OversamplingMode = DISABLE;
    if (HAL_ADC_Init(&hadc1) != HAL_OK) Error_Handler();

    multimode.Mode = ADC_MODE_INDEPENDENT;
    if (HAL_ADCEx_MultiModeConfigChannel(&hadc1, &multimode) != HAL_OK) {
        Error_Handler();
    }

    channel.Channel = ADC_CHANNEL_5;
    channel.Rank = ADC_REGULAR_RANK_1;
    channel.SamplingTime = ADC_SAMPLETIME_47CYCLES_5;
    channel.SingleDiff = ADC_SINGLE_ENDED;
    channel.OffsetNumber = ADC_OFFSET_NONE;
    channel.Offset = 0u;
    if (HAL_ADC_ConfigChannel(&hadc1, &channel) != HAL_OK) Error_Handler();
}

void MX_TIM6_Init(void)
{
    htim6.Instance = TIM6;
    htim6.Init.Prescaler = 169u;
    htim6.Init.CounterMode = TIM_COUNTERMODE_UP;
    htim6.Init.Period = 999u;
    htim6.Init.AutoReloadPreload = TIM_AUTORELOAD_PRELOAD_DISABLE;
    if (HAL_TIM_Base_Init(&htim6) != HAL_OK) Error_Handler();
}

void MX_USART1_UART_Init(void)
{
    huart1.Instance = USART1;
    huart1.Init.BaudRate = 115200u;
    huart1.Init.WordLength = UART_WORDLENGTH_8B;
    huart1.Init.StopBits = UART_STOPBITS_1;
    huart1.Init.Parity = UART_PARITY_NONE;
    huart1.Init.Mode = UART_MODE_TX_RX;
    huart1.Init.HwFlowCtl = UART_HWCONTROL_NONE;
    huart1.Init.OverSampling = UART_OVERSAMPLING_16;
    huart1.Init.OneBitSampling = UART_ONE_BIT_SAMPLE_DISABLE;
    huart1.Init.ClockPrescaler = UART_PRESCALER_DIV1;
    huart1.AdvancedInit.AdvFeatureInit = UART_ADVFEATURE_NO_INIT;
    if (HAL_UART_Init(&huart1) != HAL_OK) Error_Handler();
    if (HAL_UARTEx_SetTxFifoThreshold(&huart1, UART_TXFIFO_THRESHOLD_1_8) != HAL_OK) {
        Error_Handler();
    }
    if (HAL_UARTEx_SetRxFifoThreshold(&huart1, UART_RXFIFO_THRESHOLD_1_8) != HAL_OK) {
        Error_Handler();
    }
    if (HAL_UARTEx_DisableFifoMode(&huart1) != HAL_OK) Error_Handler();
}

void Error_Handler(void)
{
    __disable_irq();
    while (1) {
    }
}

int main(void)
{
#ifndef EFW_G431_LITETUNE
    efw_cmd_config_t command_config;
#endif
    efw_status_t status;

    HAL_Init();
    SystemClock_Config();
    status = target_watchdog_init();
    if (status != EFW_OK) Error_Handler();
    efw_g431_perf_init(&g_perf);
    efw_platform_stm32_bind_perf(&g_perf);
#ifdef EFW_G431_LCD_DIAG
    target_stress_diag_bind(&g_perf);
#endif

    MX_DMA_Init();
    MX_ADC1_Init();
    MX_TIM6_Init();
    MX_USART1_UART_Init();
#ifdef EFW_G431_LCD_DIAG
    status = target_lcd_diag_init();
    if (status != EFW_OK) Error_Handler();
#endif
    if (HAL_ADCEx_Calibration_Start(&hadc1, ADC_SINGLE_ENDED) != HAL_OK) {
        Error_Handler();
    }
    if (HAL_UART_Receive_IT(&huart1, &g_uart_rx_byte, 1u) != HAL_OK) {
        Error_Handler();
    }

    status = efw_init();
    if (status != EFW_OK) Error_Handler();
    status = efw_platform_stm32_init();
    if (status != EFW_OK) Error_Handler();
    status = efw_hal_registry_init();
    if (status != EFW_OK) Error_Handler();
    status = efw_scheduler_set_time_providers(target_time_ms, target_time_us, 0);
    if (status != EFW_OK) Error_Handler();
    status = efw_scheduler_set_fault_handler(target_watchdog_scheduler_fault, 0);
    if (status != EFW_OK) Error_Handler();

    status = efw_hal_uart_init(&g_uart1, "uart1", 115200u);
    if (status != EFW_OK) Error_Handler();
    g_uart1.huart = &huart1;
    status = efw_hal_adc_init(&g_adc1, "adc1");
    if (status != EFW_OK) Error_Handler();
    g_adc1.hadc = &hadc1;
    g_adc1.channel = ADC_CHANNEL_5;
    status = efw_hal_timer_init(&g_timer6, "timer6", 1000u);
    if (status != EFW_OK) Error_Handler();
    g_timer6.htim = &htim6;

    status = efw_hal_register(&g_uart_ops);
    if (status != EFW_OK) Error_Handler();
    status = efw_hal_register(&g_adc_ops);
    if (status != EFW_OK) Error_Handler();
    status = efw_hal_register(&g_timer_ops);
    if (status != EFW_OK) Error_Handler();

#ifdef EFW_G431_LITETUNE
    status = target_litetune_init();
    if (status != EFW_OK) Error_Handler();
#else
    command_config.write = target_cmd_write;
    command_config.write_user = &g_uart1;
    command_config.commands = g_commands;
    command_config.command_count = (uint16_t)(sizeof(g_commands) / sizeof(g_commands[0]));
    command_config.line_buffer = g_console_line;
    command_config.line_capacity = sizeof(g_console_line);
    command_config.prompt = "efw> ";
    command_config.echo_input = 1u;
    status = efw_cmd_init(&g_shell, &command_config);
    if (status != EFW_OK) Error_Handler();
#endif

#ifndef EFW_G431_LITETUNE
    status = efw_scheduler_register_descriptor(&g_console_task);
    if (status != EFW_OK) Error_Handler();
#endif
#ifdef EFW_G431_WATCHDOG_TEST
    status = efw_scheduler_register_descriptor(target_watchdog_test_task());
    if (status != EFW_OK) Error_Handler();
#endif
#ifdef EFW_G431_LCD_DIAG
    status = efw_scheduler_register_descriptor(target_lcd_diag_task());
    if (status != EFW_OK) Error_Handler();
    status = efw_scheduler_register_descriptor(target_stress_diag_task());
    if (status != EFW_OK) Error_Handler();
#endif
    status = efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN);
    if (status != EFW_OK) Error_Handler();
    status = efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING);
    if (status != EFW_OK) Error_Handler();
#ifndef EFW_G431_LITETUNE
    if (efw_cmd_prompt(&g_shell) != EFW_OK) Error_Handler();
#endif
    status = target_watchdog_start();
    if (status != EFW_OK) Error_Handler();

    while (1) {
#ifdef EFW_G431_LITETUNE
        target_litetune_process();
#else
        target_uart_tx_service();
        target_uart_service_rx_rearm();
#endif
        status = efw_scheduler_tick(1u);
        if (status == EFW_OK) target_watchdog_feed();
        target_sample_stack();
        __WFI();
    }
}
