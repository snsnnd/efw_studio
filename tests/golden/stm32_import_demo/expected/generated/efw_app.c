/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=d21868648ffa610151975ebaab1839bbee16e76ed7beb6489f868821a1b1cf57 */
#include "efw_generated.h"

#include "efw/core/channel.h"
#include "efw/core/lifecycle.h"
#include "efw/core/mailbox.h"
#include "efw/platform/platform.h"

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

static efw_app_t efw_generated_app;
static uint8_t efw_configure_done;
static uint8_t efw_configure_failed;
static uint8_t efw_shutdown_done;
static efw_status_t efw_shutdown_status;

static efw_status_t efw_generated_channels_prepare(void)
{
    return EFW_OK;
}

efw_status_t efw_generated_prepare(efw_app_step_fn_t platform_init)
{
    efw_status_t status;
    if (!platform_init) return EFW_ERR_INVALID;
    status = efw_app_prepare(&efw_generated_app, platform_init);
    if (status != EFW_OK) return status;
    efw_configure_done = 0u;
    efw_configure_failed = 0u;
    efw_shutdown_done = 0u;
    efw_shutdown_status = EFW_OK;
    status = efw_generated_channels_prepare();
    if (status != EFW_OK)
    {
        (void)efw_app_stop(&efw_generated_app);
        return status;
    }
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

efw_status_t efw_generated_start(void)
{
    if (efw_lifecycle_get_state() == EFW_LIFECYCLE_RUNNING) return EFW_OK;
    if (!efw_configure_done || efw_configure_failed) return EFW_ERR_INVALID_STATE;
    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_CONFIGURING) return EFW_ERR_INVALID_STATE;
    return efw_app_start(&efw_generated_app);
}

efw_status_t efw_generated_step(void)
{
    return efw_app_step(&efw_generated_app);
}

efw_status_t efw_generated_shutdown(void)
{
    efw_status_t status = EFW_OK;
    efw_status_t cleanup_status;
    efw_status_t app_status;
    if (efw_shutdown_done) return efw_shutdown_status;
    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_CONFIGURING && efw_lifecycle_get_state() != EFW_LIFECYCLE_MAINTENANCE && efw_lifecycle_get_state() != EFW_LIFECYCLE_SAFE_STOP)
    {
        return EFW_ERR_INVALID_STATE;
    }
    cleanup_status = efw_generated_cleanup();
    if (status == EFW_OK) status = cleanup_status;
    app_status = efw_app_stop(&efw_generated_app);
    if (status == EFW_OK) status = app_status;
    if (app_status != EFW_OK) return status;
    efw_shutdown_done = 1u;
    efw_shutdown_status = status;
    return status;
}

const char *efw_generated_input_fingerprint(void)
{
    return "d21868648ffa610151975ebaab1839bbee16e76ed7beb6489f868821a1b1cf57";
}
