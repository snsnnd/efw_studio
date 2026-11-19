/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=f54c12def76ee365b4972e27bba5f341f7c5704a5416c4d41e6516520be5b4c7 */
#include "efw_generated.h"

#include "efw/core/channel.h"
#include "efw/core/lifecycle.h"
#include "efw/core/mailbox.h"
#include "efw/platform/platform.h"

#include "Core/Inc/robot_context.h"

_Static_assert(sizeof(MotorCommand) <= 65535u, "record payload exceeds mailbox item size");
static uint8_t efw_topic_motor_topic_buffer[1u * (sizeof(MotorCommand))];
static efw_mailbox_t efw_topic_motor_topic;
_Static_assert(sizeof(SensorSample) <= 65535u, "record payload exceeds mailbox item size");
static uint8_t efw_topic_sensor_topic_buffer[1u * (sizeof(SensorSample))];
static efw_mailbox_t efw_topic_sensor_topic;
_Static_assert(sizeof(RobotStatus) <= 65535u, "record payload exceeds mailbox item size");
static uint8_t efw_topic_status_topic_buffer[1u * (sizeof(RobotStatus))];
static efw_mailbox_t efw_topic_status_topic;
static efw_mailbox_reader_t efw_reader_motor_sub;
static efw_mailbox_reader_t efw_reader_sample_sub;
static efw_mailbox_reader_t efw_reader_status_sub;
static efw_mailbox_reader_t efw_reader_telemetry_sub;

extern void Efw_MotorCommand_FromContext(MotorCommand*, const RobotContext*);
extern void Efw_MotorCommand_ToContext(const MotorCommand*, RobotContext*);
extern RobotContext *RobotContext_Global(void);
extern void Efw_SensorSample_FromContext(SensorSample*, const RobotContext*);
extern void Efw_SensorSample_ToContext(const SensorSample*, RobotContext*);
extern void Efw_RobotStatus_FromContext(RobotStatus*, const RobotContext*);
extern void Efw_RobotStatus_ToContext(const RobotStatus*, RobotContext*);

extern void App_ContextInit(void);
extern void RobotUi_EfwInit(void);
extern void RobotUi_EfwReady(void);
extern void Encoder_EfwInit(void);
extern void Encoder_EfwUpdate(void);
extern void SensorService_EfwInit(void);
extern void SensorService_EfwUpdate(void);
extern void App_HandleInputEvents(void);
extern void RobotInput_EfwInit(void);
extern void LineController_EfwUpdate(void);
extern void MotorControl_EfwInit(void);
extern void MotorControl_EfwUpdate(void);
extern void MotorControl_EfwStop(void);
extern void Telemetry_EfwProcess(void);
extern void Telemetry_EfwInit(void);
extern void Telemetry_EfwUpdate(void);
extern void RobotUi_EfwService(void);
extern void RobotUi_EfwUpdate(void);

static efw_status_t efw_task_control_control_task(void *ctx)
{
    EFW_UNUSED(ctx);
    int dirty_efw_slot_sample_sub_payload = 0;
    int tok_control_task_tick = 1;
    int tok_line_control_done = 0;
    int tok_sample_sub_out = 0;
    if (tok_control_task_tick)
    {
        App_HandleInputEvents();
    }

    if (tok_control_task_tick)
    {
        SensorSample value = {0};
        efw_status_t status = efw_mailbox_read_new_owned(&efw_topic_sensor_topic, &efw_reader_sample_sub, &efw_reader_sample_sub, &value, (uint16_t)(sizeof(value)), NULL);
        if (status == EFW_OK)
        {
            Efw_SensorSample_ToContext(&value, RobotContext_Global());
            efw_slot_sample_sub_payload_set(&value);
            dirty_efw_slot_sample_sub_payload = 1;
            tok_sample_sub_out = 1;
        }
        else if (status != EFW_ERR_NOT_FOUND && status != EFW_ERR_NOT_READY)
        {
            return status;
        }
    }

    if (tok_sample_sub_out)
    {
        LineController_EfwUpdate();
        tok_line_control_done = 1;
    }

    if (tok_line_control_done)
    {
        MotorCommand payload = {0};
        Efw_MotorCommand_FromContext(&payload, RobotContext_Global());
        efw_status_t status = efw_mailbox_publish_owned(&efw_topic_motor_topic, &efw_topic_motor_topic, &payload, (uint16_t)(sizeof(payload)), 0u);
        if (status != EFW_OK) { return status; }
    }

    if (tok_line_control_done)
    {
        RobotStatus payload = {0};
        Efw_RobotStatus_FromContext(&payload, RobotContext_Global());
        efw_status_t status = efw_mailbox_publish_owned(&efw_topic_status_topic, &efw_topic_status_topic, &payload, (uint16_t)(sizeof(payload)), 0u);
        if (status != EFW_OK) { return status; }
    }

    return EFW_OK;
}

static efw_status_t efw_task_display_ui_task(void *ctx)
{
    EFW_UNUSED(ctx);
    int dirty_efw_slot_status_sub_payload = 0;
    int tok_ui_task_tick = 1;
    int tok_status_sub_out = 0;
    if (tok_ui_task_tick)
    {
        RobotStatus value = {0};
        efw_status_t status = efw_mailbox_read_new_owned(&efw_topic_status_topic, &efw_reader_status_sub, &efw_reader_status_sub, &value, (uint16_t)(sizeof(value)), NULL);
        if (status == EFW_OK)
        {
            Efw_RobotStatus_ToContext(&value, RobotContext_Global());
            efw_slot_status_sub_payload_set(&value);
            dirty_efw_slot_status_sub_payload = 1;
            tok_status_sub_out = 1;
        }
        else if (status != EFW_ERR_NOT_FOUND && status != EFW_ERR_NOT_READY)
        {
            return status;
        }
    }

    if (tok_ui_task_tick)
    {
        RobotUi_EfwService();
    }

    if (tok_status_sub_out)
    {
        RobotUi_EfwUpdate();
    }

    return EFW_OK;
}

static efw_status_t efw_task_motion_motion_task(void *ctx)
{
    EFW_UNUSED(ctx);
    int dirty_efw_slot_motor_sub_payload = 0;
    int tok_motion_task_tick = 1;
    int tok_motor_sub_out = 0;
    if (tok_motion_task_tick)
    {
        MotorCommand value = {0};
        efw_status_t status = efw_mailbox_read_new_owned(&efw_topic_motor_topic, &efw_reader_motor_sub, &efw_reader_motor_sub, &value, (uint16_t)(sizeof(value)), NULL);
        if (status == EFW_OK)
        {
            Efw_MotorCommand_ToContext(&value, RobotContext_Global());
            efw_slot_motor_sub_payload_set(&value);
            dirty_efw_slot_motor_sub_payload = 1;
            tok_motor_sub_out = 1;
        }
        else if (status != EFW_ERR_NOT_FOUND && status != EFW_ERR_NOT_READY)
        {
            return status;
        }
    }

    if (tok_motor_sub_out)
    {
        MotorControl_EfwUpdate();
    }

    return EFW_OK;
}

static efw_status_t efw_task_sensing_sensing_task(void *ctx)
{
    EFW_UNUSED(ctx);
    int tok_sensing_task_tick = 1;
    int tok_encoder_sample_done = 0;
    int tok_imu_sample_done = 0;
    if (tok_sensing_task_tick)
    {
        SensorService_EfwUpdate();
        tok_imu_sample_done = 1;
    }

    if (tok_imu_sample_done)
    {
        Encoder_EfwUpdate();
        tok_encoder_sample_done = 1;
    }

    if (tok_encoder_sample_done)
    {
        SensorSample payload = {0};
        Efw_SensorSample_FromContext(&payload, RobotContext_Global());
        efw_status_t status = efw_mailbox_publish_owned(&efw_topic_sensor_topic, &efw_topic_sensor_topic, &payload, (uint16_t)(sizeof(payload)), 0u);
        if (status != EFW_OK) { return status; }
    }

    return EFW_OK;
}

static efw_status_t efw_task_telemetry_telemetry_task(void *ctx)
{
    EFW_UNUSED(ctx);
    int dirty_efw_slot_telemetry_sub_payload = 0;
    int tok_telemetry_task_tick = 1;
    int tok_telemetry_sub_out = 0;
    if (tok_telemetry_task_tick)
    {
        Telemetry_EfwProcess();
    }

    if (tok_telemetry_task_tick)
    {
        RobotStatus value = {0};
        efw_status_t status = efw_mailbox_read_new_owned(&efw_topic_status_topic, &efw_reader_telemetry_sub, &efw_reader_telemetry_sub, &value, (uint16_t)(sizeof(value)), NULL);
        if (status == EFW_OK)
        {
            Efw_RobotStatus_ToContext(&value, RobotContext_Global());
            efw_slot_telemetry_sub_payload_set(&value);
            dirty_efw_slot_telemetry_sub_payload = 1;
            tok_telemetry_sub_out = 1;
        }
        else if (status != EFW_ERR_NOT_FOUND && status != EFW_ERR_NOT_READY)
        {
            return status;
        }
    }

    if (tok_telemetry_sub_out)
    {
        Telemetry_EfwUpdate();
    }

    return EFW_OK;
}

static efw_status_t efw_init_system_boot_task(void *ctx)
{
    EFW_UNUSED(ctx);
    int tok_boot_task_init = 1;
    int tok_context_init_done = 0;
    int tok_display_init_done = 0;
    int tok_display_ready_done = 0;
    int tok_encoder_init_done = 0;
    int tok_imu_init_done = 0;
    int tok_input_init_done = 0;
    int tok_motor_init_done = 0;
    int tok_motor_stop_done = 0;
    if (tok_boot_task_init)
    {
        App_ContextInit();
        tok_context_init_done = 1;
    }

    if (tok_context_init_done)
    {
        RobotInput_EfwInit();
        tok_input_init_done = 1;
    }

    if (tok_input_init_done)
    {
        MotorControl_EfwInit();
        tok_motor_init_done = 1;
    }

    if (tok_motor_init_done)
    {
        MotorControl_EfwStop();
        tok_motor_stop_done = 1;
    }

    if (tok_motor_stop_done)
    {
        Encoder_EfwInit();
        tok_encoder_init_done = 1;
    }

    if (tok_encoder_init_done)
    {
        SensorService_EfwInit();
        tok_imu_init_done = 1;
    }

    if (tok_imu_init_done)
    {
        RobotUi_EfwInit();
        tok_display_init_done = 1;
    }

    if (tok_display_init_done)
    {
        RobotUi_EfwReady();
        tok_display_ready_done = 1;
    }

    if (tok_display_ready_done)
    {
        Telemetry_EfwInit();
    }

    return EFW_OK;
}

static const efw_task_descriptor_t g_desc_efw_task_control_control_task = {
    "task/control/control_task",
    efw_task_control_control_task,
    NULL,
    {10u, 10u, 10000u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
};

static const efw_task_descriptor_t g_desc_efw_task_display_ui_task = {
    "task/display/ui_task",
    efw_task_display_ui_task,
    NULL,
    {1u, 1u, 1000u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
};

static const efw_task_descriptor_t g_desc_efw_task_motion_motion_task = {
    "task/motion/motion_task",
    efw_task_motion_motion_task,
    NULL,
    {10u, 10u, 10000u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
};

static const efw_task_descriptor_t g_desc_efw_task_sensing_sensing_task = {
    "task/sensing/sensing_task",
    efw_task_sensing_sensing_task,
    NULL,
    {10u, 10u, 10000u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
};

static const efw_task_descriptor_t g_desc_efw_task_telemetry_telemetry_task = {
    "task/telemetry/telemetry_task",
    efw_task_telemetry_telemetry_task,
    NULL,
    {1u, 1u, 1000u, EFW_MODULE_CRITICALITY_NORMAL, EFW_MODULE_OVERRUN_RECORD, EFW_MODULE_CALLBACK_FAILURE_RECORD},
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
static uint8_t efw_task_registered_1;
static uint8_t efw_task_registered_2;
static uint8_t efw_task_registered_3;
static uint8_t efw_task_registered_4;
static efw_app_t efw_generated_app;
static uint8_t efw_configure_done;
static uint8_t efw_configure_failed;
static uint8_t efw_shutdown_done;
static efw_status_t efw_shutdown_status;

static efw_status_t efw_generated_channels_prepare(void)
{
    efw_status_t status;
    status = efw_mailbox_init_owned(&efw_topic_motor_topic, efw_topic_motor_topic_buffer, (uint16_t)sizeof(efw_topic_motor_topic_buffer), &efw_topic_motor_topic, &efw_topic_motor_topic);
    if (status != EFW_OK)
    {
        return status;
    }
    status = efw_mailbox_init_owned(&efw_topic_sensor_topic, efw_topic_sensor_topic_buffer, (uint16_t)sizeof(efw_topic_sensor_topic_buffer), &efw_topic_sensor_topic, &efw_topic_sensor_topic);
    if (status != EFW_OK)
    {
        return status;
    }
    status = efw_mailbox_init_owned(&efw_topic_status_topic, efw_topic_status_topic_buffer, (uint16_t)sizeof(efw_topic_status_topic_buffer), &efw_topic_status_topic, &efw_topic_status_topic);
    if (status != EFW_OK)
    {
        return status;
    }
    status = efw_mailbox_reader_init_owned(&efw_reader_motor_sub, &efw_reader_motor_sub);
    if (status != EFW_OK)
    {
        return status;
    }
    status = efw_mailbox_reader_init_owned(&efw_reader_sample_sub, &efw_reader_sample_sub);
    if (status != EFW_OK)
    {
        return status;
    }
    status = efw_mailbox_reader_init_owned(&efw_reader_status_sub, &efw_reader_status_sub);
    if (status != EFW_OK)
    {
        return status;
    }
    status = efw_mailbox_reader_init_owned(&efw_reader_telemetry_sub, &efw_reader_telemetry_sub);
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
    efw_task_registered_2 = 0u;
    efw_task_registered_3 = 0u;
    efw_task_registered_4 = 0u;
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
    status = efw_init_system_boot_task(NULL);
    if (status != EFW_OK)
    {
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_control_control_task);
    if (status != EFW_OK)
    {
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_0 = 1u;
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_display_ui_task);
    if (status != EFW_OK)
    {
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/control/control_task");
        if (current == EFW_OK) efw_task_registered_0 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_1 = 1u;
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_motion_motion_task);
    if (status != EFW_OK)
    {
    if (efw_task_registered_1)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/display/ui_task");
        if (current == EFW_OK) efw_task_registered_1 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/control/control_task");
        if (current == EFW_OK) efw_task_registered_0 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_2 = 1u;
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_sensing_sensing_task);
    if (status != EFW_OK)
    {
    if (efw_task_registered_2)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/motion/motion_task");
        if (current == EFW_OK) efw_task_registered_2 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_1)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/display/ui_task");
        if (current == EFW_OK) efw_task_registered_1 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/control/control_task");
        if (current == EFW_OK) efw_task_registered_0 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_3 = 1u;
    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_telemetry_telemetry_task);
    if (status != EFW_OK)
    {
    if (efw_task_registered_3)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/sensing/sensing_task");
        if (current == EFW_OK) efw_task_registered_3 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_2)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/motion/motion_task");
        if (current == EFW_OK) efw_task_registered_2 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_1)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/display/ui_task");
        if (current == EFW_OK) efw_task_registered_1 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/control/control_task");
        if (current == EFW_OK) efw_task_registered_0 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
        efw_generated_cleanup();
        efw_configure_failed = 1u;
        return status;
    }
    efw_task_registered_4 = 1u;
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
    if (efw_task_registered_4)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/telemetry/telemetry_task");
        if (current == EFW_OK) efw_task_registered_4 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_3)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/sensing/sensing_task");
        if (current == EFW_OK) efw_task_registered_3 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_2)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/motion/motion_task");
        if (current == EFW_OK) efw_task_registered_2 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_1)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/display/ui_task");
        if (current == EFW_OK) efw_task_registered_1 = 0u;
        if (current != EFW_OK && status == EFW_OK) status = current;
    }
    if (efw_task_registered_0)
    {
        current = efw_app_remove_task(&efw_generated_app, "task/control/control_task");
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
    return "f54c12def76ee365b4972e27bba5f341f7c5704a5416c4d41e6516520be5b4c7";
}
