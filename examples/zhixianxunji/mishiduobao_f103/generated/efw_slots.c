/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=f54c12def76ee365b4972e27bba5f341f7c5704a5416c4d41e6516520be5b4c7 */
#include "efw_slots.h"

static MotorCommand efw_slot_motor_sub_payload;
static SensorSample efw_slot_sample_sub_payload;
static RobotStatus efw_slot_status_sub_payload;
static RobotStatus efw_slot_telemetry_sub_payload;


void efw_slot_motor_sub_payload_set(const MotorCommand *value)
{
    efw_slot_motor_sub_payload = *value;
}

void efw_slot_motor_sub_payload_get(MotorCommand *out)
{
    *out = efw_slot_motor_sub_payload;
}

void efw_slot_sample_sub_payload_set(const SensorSample *value)
{
    efw_slot_sample_sub_payload = *value;
}

void efw_slot_sample_sub_payload_get(SensorSample *out)
{
    *out = efw_slot_sample_sub_payload;
}

void efw_slot_status_sub_payload_set(const RobotStatus *value)
{
    efw_slot_status_sub_payload = *value;
}

void efw_slot_status_sub_payload_get(RobotStatus *out)
{
    *out = efw_slot_status_sub_payload;
}

void efw_slot_telemetry_sub_payload_set(const RobotStatus *value)
{
    efw_slot_telemetry_sub_payload = *value;
}

void efw_slot_telemetry_sub_payload_get(RobotStatus *out)
{
    *out = efw_slot_telemetry_sub_payload;
}
