/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=06f851e35427a7261c0d0df1a36bd05d5f1c65d191cce9eb565ae82ff5e58afa */
#include "efw_generated.h"

#include "efw/core/channel.h"
#include "efw/core/lifecycle.h"
#include "efw/core/mailbox.h"
#include "efw/platform/platform.h"

static uint8_t efw_topic_line_topic_buffer[1u * (sizeof(uint8_t))];
static efw_mailbox_t efw_topic_line_topic;
static efw_mailbox_reader_t efw_reader_subscribe_line;

extern void MotorControl_EfwInit(void);
extern void LineControl_EfwUpdate(uint8_t);
extern uint8_t LineSensor_EfwUpdate(void);
extern void Motor_EfwApply(void);
extern void MotorControl_EfwStop(void);
extern void LineSensor_EfwInit(void);

static efw_status_t efw_task_sensing_sense_tick(void *ctx)
{
    EFW_UNUSED(ctx);
    int dirty_efw_slot_line_sensor_mask = 0;
    int tok_sense_tick_tick = 1;
    int tok_line_sensor_done = 0;
    if (tok_sense_tick_tick)
    {
        uint8_t value = LineSensor_EfwUpdate();
        efw_slot_line_sensor_mask_set(value);
        dirty_efw_slot_line_sensor_mask = 1;
        tok_line_sensor_done = 1;
    }

    if (tok_line_sensor_done && dirty_efw_slot_line_sensor_mask)
    {
        uint8_t in_payload = efw_slot_line_sensor_mask_get();
        efw_status_t status = efw_mailbox_publish_owned(&efw_topic_line_topic, &efw_topic_line_topic, &in_payload, (uint16_t)(sizeof(in_payload)), 0u);
        if (status != EFW_OK) { return status; }
    }

    return EFW_OK;
}

static efw_status_t efw_task_control_control_tick(void *ctx)
{
    EFW_UNUSED(ctx);
    int dirty_efw_slot_subscribe_line_payload = 0;
    int tok_control_tick_tick = 1;
    int tok_line_control_done = 0;
    int tok_subscribe_line_out = 0;
    if (tok_control_tick_tick)
    {
        uint8_t value = 0;
        efw_status_t status = efw_mailbox_read_new_owned(&efw_topic_line_topic, &efw_reader_subscribe_line, &efw_reader_subscribe_line, &value, (uint16_t)(sizeof(value)), NULL);
        if (status == EFW_OK)
        {
            efw_slot_subscribe_line_payload_set(value);
            dirty_efw_slot_subscribe_line_payload = 1;
            tok_subscribe_line_out = 1;
        }
        else if (status != EFW_ERR_NOT_FOUND && status != EFW_ERR_NOT_READY)
        {
            return status;
        }
    }

    if (tok_subscribe_line_out && dirty_efw_slot_subscribe_line_payload)
    {
        uint8_t in_mask = efw_slot_subscribe_line_payload_get();
        LineControl_EfwUpdate(in_mask);
        tok_line_control_done = 1;
    }

    if (tok_line_control_done)
    {
        Motor_EfwApply();
    }

    return EFW_OK;
}

static efw_status_t efw_init_sensing_sense_boot(void *ctx)
{
    EFW_UNUSED(ctx);
    int tok_sense_boot_init = 1;
    if (tok_sense_boot_init)
    {
        LineSensor_EfwInit();
    }

    return EFW_OK;
}

static efw_status_t efw_init_control_boot(void *ctx)
{
    EFW_UNUSED(ctx);
    int tok_boot_init = 1;
    if (tok_boot_init)
    {
        MotorControl_EfwInit();
    }

    return EFW_OK;
}

static const efw_task_descriptor_t g_desc_efw_task_sensing_sense_tick = {
    "task/sensing/sense_tick",
    efw_task_sensing_sense_tick,
    NULL,
    {10u, 10u, 500u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
};

static const efw_task_descriptor_t g_desc_efw_task_control_control_tick = {
    "task/control/control_tick",
    efw_task_control_control_tick,
    NULL,
    {10u, 10u, 1000u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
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

static uint8_t efw_lifecycle_motor;
static uint8_t efw_task_registered_0;
static uint8_t efw_task_registered_1;
static efw_app_t efw_generated_app;
static uint8_t efw_configure_done;
static uint8_t efw_configure_failed;
static uint8_t efw_shutdown_done;
static efw_status_t efw_shutdown_status;

static efw_status_t efw_generated_channels_prepare(void)
{
    efw_status_t status;
    status = efw_mailbox_init_owned(&efw_topic_line_topic, efw_topic_line_topic_buffer, (uint16_t)sizeof(efw_topic_line_topic_buffer), &efw_topic_line_topic, &efw_topic_line_topic);
    if (status != EFW_OK)
    {
        return status;
    }
    status = efw_mailbox_reader_init_owned(&efw_reader_subscribe_line, &efw_reader_subscribe_line);
    if (status != EFW_OK)
    {
        return status;
    }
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
    efw_task_registered_1 = 0u;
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
    efw_status_t status = EFW_OK;
    efw_status_t current;
    if (efw_lifecycle_motor)
    {
        efw_lifecycle_motor = 0u;
        MotorControl_EfwStop();
    }
    return status;
}

efw_status_t efw_generated_configure(void)
{
    efw_status_t status;
    efw_status_t current;
    if (efw_configure_done) return EFW_ERR_ALREADY_EXISTS;
    if (efw_configure_failed) return EFW_ERR_INVALID_STATE;
    status = efw_init_sensing_sense_boot(NULL);
    if (status != EFW_OK)
    {
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_lifecycle_motor = 1u;
    status = efw_init_control_boot(NULL);
    if (status != EFW_OK)
    {
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_sensing_sense_tick);
    if (status != EFW_OK)
    {
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_0 = 1u;
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_control_control_tick);
    if (status != EFW_OK)
    {
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/sensing/sense_tick");
        if (current == EFW_OK) efw_task_registered_0 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_1 = 1u;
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
    if (efw_task_registered_1)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/control/control_tick");
        if (current == EFW_OK) efw_task_registered_1 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/sensing/sense_tick");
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
    return "06f851e35427a7261c0d0df1a36bd05d5f1c65d191cce9eb565ae82ff5e58afa";
}
