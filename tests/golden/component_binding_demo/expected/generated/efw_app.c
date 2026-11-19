/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=82a87468f60b139e959513358cc58e8f00c3d4d6bbec83687a7f9ee3f316733c */
#include "efw_generated.h"

#include "efw/core/channel.h"
#include "efw/core/lifecycle.h"
#include "efw/core/mailbox.h"
#include "efw/platform/platform.h"

#include "src/components.h"

static SensorContext efw_context_sensor1 = { .scale = 1.0f };

extern void write_temperature(float);
extern float scale_temperature(float);
extern float read_temperature(SensorContext*);

static efw_status_t efw_task_root_module_task1(void *ctx)
{
    EFW_UNUSED(ctx);
    int dirty_efw_slot_processor1_out = 0;
    int dirty_efw_slot_sensor1_value = 0;
    int tok_task1_tick = 1;
    if (tok_task1_tick)
    {
        float value = read_temperature(&efw_context_sensor1);
        efw_slot_sensor1_value_set(value);
        dirty_efw_slot_sensor1_value = 1;
    }

    if (dirty_efw_slot_sensor1_value)
    {
        float in_raw = efw_slot_sensor1_value_get();
        float value = scale_temperature(in_raw);
        efw_slot_processor1_out_set(value);
        dirty_efw_slot_processor1_out = 1;
    }

    if (dirty_efw_slot_processor1_out)
    {
        float in_value = efw_slot_processor1_out_get();
        write_temperature(in_value);
    }

    return EFW_OK;
}

static const efw_task_descriptor_t g_desc_efw_task_root_module_task1 = {
    "task/root_module/task1",
    efw_task_root_module_task1,
    NULL,
    {10u, 10u, 10000u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
};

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

static uint8_t efw_task_registered_0;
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
    efw_task_registered_0 = 0u;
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
    efw_status_t status;
    efw_status_t current;
    if (efw_configure_done) return EFW_ERR_ALREADY_EXISTS;
    if (efw_configure_failed) return EFW_ERR_INVALID_STATE;
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_root_module_task1);
    if (status != EFW_OK)
    {
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_0 = 1u;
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
    efw_status_t current;
    if (efw_shutdown_done) return efw_shutdown_status;
    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_CONFIGURING && efw_lifecycle_get_state() != EFW_LIFECYCLE_MAINTENANCE && efw_lifecycle_get_state() != EFW_LIFECYCLE_SAFE_STOP)
    {
        return EFW_ERR_INVALID_STATE;
    }
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/root_module/task1");
        if (current == EFW_OK) efw_task_registered_0 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (status != EFW_OK) return status;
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
    return "82a87468f60b139e959513358cc58e8f00c3d4d6bbec83687a7f9ee3f316733c";
}
