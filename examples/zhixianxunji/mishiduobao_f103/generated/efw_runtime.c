/* 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。 */
#include <stdbool.h>
#include <stdint.h>
#include "efw_runtime.h"
#include "efw_messages.h"
#include "main.h"
#include "robot_context.h"
static SensorSample efw_topic_sensor_topic_payload;
static volatile uint32_t efw_topic_sensor_topic_sequence;
static void efw_topic_sensor_topic_publish(void) { Efw_SensorSample_FromContext(&efw_topic_sensor_topic_payload, RobotContext_Global()); efw_topic_sensor_topic_sequence++; }
static MotorCommand efw_topic_motor_topic_payload;
static volatile uint32_t efw_topic_motor_topic_sequence;
static void efw_topic_motor_topic_publish(void) { Efw_MotorCommand_FromContext(&efw_topic_motor_topic_payload, RobotContext_Global()); efw_topic_motor_topic_sequence++; }
static RobotStatus efw_topic_status_topic_payload;
static volatile uint32_t efw_topic_status_topic_sequence;
static void efw_topic_status_topic_publish(void) { Efw_RobotStatus_FromContext(&efw_topic_status_topic_payload, RobotContext_Global()); efw_topic_status_topic_sequence++; }
static uint32_t efw_topic_sensor_topic_seen_sample_sub;
static uint32_t efw_topic_motor_topic_seen_motor_sub;
static uint32_t efw_topic_status_topic_seen_status_sub;
static uint32_t efw_topic_status_topic_seen_telemetry_sub;
extern void App_ContextInit(void);
extern void RobotInput_EfwInit(void);
extern void MotorControl_EfwInit(void);
extern void MotorControl_EfwStop(void);
extern void Encoder_EfwInit(void);
extern void SensorService_EfwInit(void);
extern void RobotUi_EfwInit(void);
extern void RobotUi_EfwReady(void);
extern void Telemetry_EfwInit(void);
extern void SensorService_EfwUpdate(void);
extern void Encoder_EfwUpdate(void);
extern void App_HandleInputEvents(void);
extern void LineController_EfwUpdate(void);
extern void MotorControl_EfwUpdate(void);
extern void RobotUi_EfwService(void);
extern void RobotUi_EfwUpdate(void);
extern void Telemetry_EfwProcess(void);
extern void Telemetry_EfwUpdate(void);

void efw_component_init(void) {
    App_ContextInit();
    RobotInput_EfwInit();
    MotorControl_EfwInit();
    MotorControl_EfwStop();
    Encoder_EfwInit();
    SensorService_EfwInit();
    RobotUi_EfwInit();
    RobotUi_EfwReady();
    Telemetry_EfwInit();
}

void efw_component_tick(void) {
    uint32_t efw_now = HAL_GetTick();
    {
        static uint32_t efw_last_sensing_task;
        if ((uint32_t)(efw_now - efw_last_sensing_task) >= 10U) {
            efw_last_sensing_task = efw_now;
            SensorService_EfwUpdate();
            Encoder_EfwUpdate();
            efw_topic_sensor_topic_publish();
        }
    }
    {
        static uint32_t efw_last_control_task;
        if ((uint32_t)(efw_now - efw_last_control_task) >= 10U) {
            efw_last_control_task = efw_now;
            App_HandleInputEvents();
            if (efw_topic_sensor_topic_sequence != efw_topic_sensor_topic_seen_sample_sub) {
                efw_topic_sensor_topic_seen_sample_sub = efw_topic_sensor_topic_sequence;
                Efw_SensorSample_ToContext(&efw_topic_sensor_topic_payload, RobotContext_Global());
                LineController_EfwUpdate();
                efw_topic_motor_topic_publish();
                efw_topic_status_topic_publish();
            }
        }
    }
    {
        static uint32_t efw_last_motion_task;
        if ((uint32_t)(efw_now - efw_last_motion_task) >= 10U) {
            efw_last_motion_task = efw_now;
            if (efw_topic_motor_topic_sequence != efw_topic_motor_topic_seen_motor_sub) {
                efw_topic_motor_topic_seen_motor_sub = efw_topic_motor_topic_sequence;
                Efw_MotorCommand_ToContext(&efw_topic_motor_topic_payload, RobotContext_Global());
                MotorControl_EfwUpdate();
            }
        }
    }
    {
        static uint32_t efw_last_ui_task;
        if ((uint32_t)(efw_now - efw_last_ui_task) >= 1U) {
            efw_last_ui_task = efw_now;
            RobotUi_EfwService();
            if (efw_topic_status_topic_sequence != efw_topic_status_topic_seen_status_sub) {
                efw_topic_status_topic_seen_status_sub = efw_topic_status_topic_sequence;
                Efw_RobotStatus_ToContext(&efw_topic_status_topic_payload, RobotContext_Global());
                RobotUi_EfwUpdate();
            }
        }
    }
    {
        static uint32_t efw_last_telemetry_task;
        if ((uint32_t)(efw_now - efw_last_telemetry_task) >= 1U) {
            efw_last_telemetry_task = efw_now;
            Telemetry_EfwProcess();
            if (efw_topic_status_topic_sequence != efw_topic_status_topic_seen_telemetry_sub) {
                efw_topic_status_topic_seen_telemetry_sub = efw_topic_status_topic_sequence;
                Efw_RobotStatus_ToContext(&efw_topic_status_topic_payload, RobotContext_Global());
                Telemetry_EfwUpdate();
            }
        }
    }
}
