/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=f54c12def76ee365b4972e27bba5f341f7c5704a5416c4d41e6516520be5b4c7 */
#ifndef EFW_GENERATED_SLOTS_H
#define EFW_GENERATED_SLOTS_H

#include <stdbool.h>
#include <stdint.h>

#include "efw_messages.h"

#ifdef __cplusplus
extern "C" {
#endif

void efw_slot_motor_sub_payload_set(const MotorCommand *value);
void efw_slot_motor_sub_payload_get(MotorCommand *out);
void efw_slot_sample_sub_payload_set(const SensorSample *value);
void efw_slot_sample_sub_payload_get(SensorSample *out);
void efw_slot_status_sub_payload_set(const RobotStatus *value);
void efw_slot_status_sub_payload_get(RobotStatus *out);
void efw_slot_telemetry_sub_payload_set(const RobotStatus *value);
void efw_slot_telemetry_sub_payload_get(RobotStatus *out);

#ifdef __cplusplus
}
#endif

#endif /* EFW_GENERATED_SLOTS_H */
