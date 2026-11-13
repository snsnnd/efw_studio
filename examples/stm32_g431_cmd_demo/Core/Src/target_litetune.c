#include "target_litetune.h"

#ifdef EFW_G431_LITETUNE

#include "main.h"

#include "efw/debug/efw_debug.h"
#include "efw/debug/efw_debug_litetune.h"
#include "efw/debug/litetune/litetune.h"
#include "efw/platform/platform.h"

#include <string.h>

/* LiteTune's async send callback receives the library-owned aggregate buffer.
 * Copy it into target-owned static storage before returning; the UART ISR then
 * releases the library buffer only after HAL reports transmission complete. */
static uint8_t g_litetune_tx_buffer[LT_TX_SENDING_BUFFER_SIZE];
static volatile uint8_t g_litetune_tx_active;
static volatile uint32_t g_litetune_tx_error_count;
static volatile uint32_t g_litetune_rx_error_count;
static uint64_t g_litetune_next_frame_id = 1u;
static uint32_t g_litetune_report_period_ms = 100u;
static const uint32_t g_litetune_report_period_min_ms = 20u;
static const uint32_t g_litetune_report_period_max_ms = 1000u;
static uint32_t g_litetune_last_report_ms;

static uint64_t target_litetune_next_frame_id(void)
{
    uint64_t id = g_litetune_next_frame_id++;
    if (id == 0u) {
        id = 1u;
        g_litetune_next_frame_id = 2u;
    }
    return id;
}

static efw_status_t target_litetune_send(const void *data, uint16_t length)
{
    efw_platform_critical_state_t state;
    HAL_StatusTypeDef hal_status;

    if (!data || length == 0u || length > sizeof(g_litetune_tx_buffer)) {
        return EFW_ERR_RANGE;
    }

    state = efw_platform_critical_enter();
    if (g_litetune_tx_active != 0u) {
        efw_platform_critical_exit(state);
        return EFW_ERR_BUSY;
    }
    (void)memcpy(g_litetune_tx_buffer, data, length);
    g_litetune_tx_active = 1u;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(state);

    hal_status = HAL_UART_Transmit_IT(&huart1, g_litetune_tx_buffer, length);
    if (hal_status == HAL_OK) {
        return EFW_OK;
    }

    state = efw_platform_critical_enter();
    g_litetune_tx_active = 0u;
    if (g_litetune_tx_error_count != UINT32_MAX) ++g_litetune_tx_error_count;
    efw_platform_critical_exit(state);
    return hal_status == HAL_BUSY ? EFW_ERR_BUSY : EFW_ERR_IO;
}

efw_status_t target_litetune_init(void)
{
    static const efw_debug_litetune_config_t config = {
        target_litetune_send,
        target_litetune_next_frame_id,
        "efw-g431",
        LT_FEATURE_ALL_STANDARD,
        100u,
        EFW_DEBUG_LITETUNE_SEND_ASYNC
    };
    efw_status_t status;

    status = efw_debug_init();
    if (status != EFW_OK) return status;
    status = efw_debug_register_writable(
        "litetune.report_period_ms",
        EFW_DEBUG_TYPE_U32,
        &g_litetune_report_period_ms,
        &g_litetune_report_period_min_ms,
        &g_litetune_report_period_max_ms);
    if (status != EFW_OK) return status;
    return efw_debug_litetune_init(&config);
}

void target_litetune_process(void)
{
    uint32_t now_ms;
    uint32_t period_ms;

    /* Both the protocol parser and the parameter commit are task-context
     * operations.  The commit is deliberately done before telemetry is
     * generated, so a new period is effective at the next safe cycle. */
    (void)efw_debug_update();
    (void)efw_debug_litetune_sync_all();
    (void)efw_debug_litetune_process_budget(1u);

    now_ms = HAL_GetTick();
    period_ms = g_litetune_report_period_ms;
    if (period_ms < g_litetune_report_period_min_ms) {
        period_ms = g_litetune_report_period_min_ms;
    } else if (period_ms > g_litetune_report_period_max_ms) {
        period_ms = g_litetune_report_period_max_ms;
    }
    if ((uint32_t)(now_ms - g_litetune_last_report_ms) >= period_ms) {
        (void)efw_debug_litetune_report();
        g_litetune_last_report_ms = now_ms;
    }
    (void)efw_debug_litetune_process_budget(1u);
}

void target_litetune_rx_byte(uint8_t byte)
{
    if (efw_debug_litetune_rx(&byte, 1u) != EFW_OK &&
        g_litetune_rx_error_count != UINT32_MAX) {
        ++g_litetune_rx_error_count;
    }
}

void target_litetune_tx_complete(void)
{
    g_litetune_tx_active = 0u;
    efw_debug_litetune_tx_complete();
}

void target_litetune_tx_error(void)
{
    if (g_litetune_tx_active == 0u) {
        if (g_litetune_tx_error_count != UINT32_MAX) ++g_litetune_tx_error_count;
        return;
    }
    g_litetune_tx_active = 0u;
    if (g_litetune_tx_error_count != UINT32_MAX) ++g_litetune_tx_error_count;
    /* LiteTune has one bounded async completion hook.  Releasing the in-flight
     * frame on a HAL error preserves liveness; the transport error is retained
     * in the target counter and the next process cycle may retry queued data. */
    efw_debug_litetune_tx_complete();
}

uint32_t target_litetune_tx_error_count(void)
{
    return g_litetune_tx_error_count;
}

uint32_t target_litetune_rx_error_count(void)
{
    return g_litetune_rx_error_count;
}

#endif /* EFW_G431_LITETUNE */
