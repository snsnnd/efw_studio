/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=06f851e35427a7261c0d0df1a36bd05d5f1c65d191cce9eb565ae82ff5e58afa */
#include "efw_slots.h"

static uint8_t efw_slot_line_sensor_mask = 0;
static uint8_t efw_slot_subscribe_line_payload = 0;


void efw_slot_line_sensor_mask_set(uint8_t value)
{
    efw_slot_line_sensor_mask = value;
}

uint8_t efw_slot_line_sensor_mask_get(void)
{
    return efw_slot_line_sensor_mask;
}

void efw_slot_subscribe_line_payload_set(uint8_t value)
{
    efw_slot_subscribe_line_payload = value;
}

uint8_t efw_slot_subscribe_line_payload_get(void)
{
    return efw_slot_subscribe_line_payload;
}
