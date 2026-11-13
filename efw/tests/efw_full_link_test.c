#include "efw/core/common.h"
#include "efw/debug/efw_debug_litetune.h"
#include "efw/platform/platform.h"

#if EFW_ENABLE_DEBUG
#include "efw/debug/efw_debug_async.h"
#endif

/* The host link test supplies the target-owned debug transport hooks. */
#if EFW_ENABLE_DEBUG
uint32_t efw_debug_get_us(void)
{
    return efw_platform_time_us();
}

efw_status_t efw_debug_start_dma(const uint8_t *data, uint16_t length)
{
    EFW_UNUSED(data);
    EFW_UNUSED(length);
    return EFW_ERR_UNSUPPORTED;
}

void efw_debug_register_tx_callback(void (*callback)(void))
{
    EFW_UNUSED(callback);
}
#endif

int main(void)
{
    if (efw_debug_litetune_register_all() != EFW_ERR_UNSUPPORTED ||
        efw_debug_litetune_sync_all() != EFW_ERR_UNSUPPORTED) {
        return 1;
    }
    return 0;
}
