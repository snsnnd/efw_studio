/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=b31d2a591d9dbf29353371834ee8a3c879edeafd71ae52da3d2c9b535bcdacef */
#include "efw_generated.h"

#include "efw/core/channel.h"
#include "efw/core/lifecycle.h"
#include "efw/core/mailbox.h"
#include "efw/module/module.h"
#include "efw/platform/platform.h"
#include "internal/scheduler.h"

uint16_t efw_generated_state_current(uint16_t machine_index)
{
    switch (machine_index)
    {
    default: return UINT16_MAX;
    }
}

efw_status_t efw_generated_state_post(uint16_t machine_index, uint16_t event_index)
{
    efw_platform_critical_state_t critical;
    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_RUNNING) return EFW_ERR_INVALID_STATE;
    if (efw_platform_is_initialized() && efw_platform_in_isr())
    {
        return EFW_ERR_INVALID_STATE;
    }
    switch (machine_index)
    {
    default: return EFW_ERR_RANGE;
    }
}

static uint8_t efw_configure_done;
static uint8_t efw_configure_failed;
static uint8_t efw_shutdown_done;
static efw_status_t efw_shutdown_status;

efw_status_t efw_generated_prepare(void)
{
    return EFW_OK;
}

static efw_status_t efw_generated_cleanup(void)
{
    return EFW_OK;
}

efw_status_t efw_generated_configure(void)
{
    if (efw_configure_done) return EFW_ERR_ALREADY_EXISTS;
    if (efw_configure_failed) return EFW_ERR_INVALID_STATE;
    efw_configure_done = 1u;
    return EFW_OK;
}

efw_status_t efw_generated_shutdown(void)
{
    if (efw_shutdown_done) return efw_shutdown_status;
    efw_generated_cleanup();
    efw_shutdown_done = 1u;
    efw_shutdown_status = EFW_OK;
    return EFW_OK;
}

const char *efw_generated_input_fingerprint(void)
{
    return "b31d2a591d9dbf29353371834ee8a3c879edeafd71ae52da3d2c9b535bcdacef";
}
