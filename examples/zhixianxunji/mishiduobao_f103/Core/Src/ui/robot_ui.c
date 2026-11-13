#include "main.h"
#include "oled.h"
#include "robot_ui.h"
#include "sensor_service.h"

static const uint8_t glyph_jing[32] = {
  0x12,0x10,0xFF,0xF0,0x20,0x3E,0x7F,0x64,0xA5,0x5C,0x3D,0x18,0x27,0x66,0x00,0x80,
  0x7F,0xFE,0x00,0x00,0x1F,0xF8,0x00,0x00,0x1F,0xF8,0x10,0x08,0x1F,0xF8,0x00,0x00
};
static const uint8_t glyph_cha[32] = {
  0x01,0x00,0x00,0x80,0x7F,0xFE,0x40,0x02,0x48,0x82,0x1F,0xFC,0x23,0x4C,0x5E,0x30,
  0xAF,0xF0,0x10,0x08,0xFF,0xFE,0x00,0x80,0x0C,0xB0,0x18,0x8C,0x63,0x86,0x00,0x00
};
static const uint8_t glyph_tu[32] = {
  0x01,0x00,0x01,0x00,0x01,0x00,0x01,0x00,0x01,0x00,0x7F,0xFE,0x01,0x00,0x01,0x00,
  0x01,0x00,0x01,0x00,0x01,0x00,0x01,0x00,0x01,0x00,0xFF,0xFF,0x00,0x00,0x00,0x00
};
static const uint8_t glyph_fei[32] = {
  0x7F,0xFE,0x41,0x20,0x41,0x20,0x5F,0x3E,0x41,0x20,0x41,0x20,0x5F,0x3C,0x41,0x20,
  0x41,0x20,0x7F,0x3E,0x41,0x20,0x41,0x20,0x41,0x20,0x7F,0xFE,0x00,0x00,0x00,0x00
};

static void FormatSpeed(char label, int32_t value, char out[12])
{
  uint16_t magnitude;
  if (value > 9999) value = 9999;
  if (value < -9999) value = -9999;
  magnitude = (uint16_t)((value < 0) ? -value : value);
  out[0] = label;
  out[1] = ':';
  out[2] = (value < 0) ? '-' : '+';
  out[3] = (char)('0' + ((magnitude / 1000U) % 10U));
  out[4] = (char)('0' + ((magnitude / 100U) % 10U));
  out[5] = (char)('0' + ((magnitude / 10U) % 10U));
  out[6] = (char)('0' + (magnitude % 10U));
  out[7] = ' ';
  out[8] = 'C';
  out[9] = 'P';
  out[10] = 'S';
  out[11] = '\0';
}

static void FormatYaw(char out[8])
{
  int32_t degrees;
  uint16_t magnitude;

  if (SensorService_IsAvailable() == 0U) {
    out[0] = 'M';
    out[1] = 'P';
    out[2] = 'U';
    out[3] = ' ';
    out[4] = 'E';
    out[5] = 'R';
    out[6] = 'R';
    out[7] = '\0';
    return;
  }

  degrees = SensorService_GetYawMilliDeg() / 1000L;
  if (degrees > 999) degrees = 999;
  if (degrees < -999) degrees = -999;
  magnitude = (uint16_t)((degrees < 0) ? -degrees : degrees);
  out[0] = 'Y';
  out[1] = ':';
  out[2] = (degrees < 0) ? '-' : '+';
  out[3] = (char)('0' + ((magnitude / 100U) % 10U));
  out[4] = (char)('0' + ((magnitude / 10U) % 10U));
  out[5] = (char)('0' + (magnitude % 10U));
  out[6] = '\0';
  out[7] = '\0';
}

void RobotUi_Init(void)
{
  (void)OLED_Init();
}

/* @efw.function type=system.action label="OLED 初始化" */
void RobotUi_EfwInit(void)
{
  RobotUi_Init();
}

void RobotUi_ServiceBuzzer(RobotContext *context)
{
  if ((int32_t)(HAL_GetTick() - context->buzzer_deadline) >= 0) {
    HAL_GPIO_WritePin(BUZZER_GPIO_Port, BUZZER_Pin, GPIO_PIN_RESET);
  }
}

void RobotUi_Beep(RobotContext *context, uint32_t milliseconds)
{
  HAL_GPIO_WritePin(BUZZER_GPIO_Port, BUZZER_Pin, GPIO_PIN_SET);
  context->buzzer_deadline = HAL_GetTick() + milliseconds;
}

void RobotUi_UpdateLeds(const RobotContext *context)
{
  HAL_GPIO_WritePin(LED1_GPIO_Port, LED1_Pin, (context->role == ROLE_POLICE) ? GPIO_PIN_RESET : GPIO_PIN_SET);
  HAL_GPIO_WritePin(LED2_GPIO_Port, LED2_Pin, (context->role == ROLE_THIEF) ? GPIO_PIN_RESET : GPIO_PIN_SET);
  HAL_GPIO_WritePin(LED3_GPIO_Port, LED3_Pin, (context->state == ROBOT_RUNNING) ? GPIO_PIN_RESET : GPIO_PIN_SET);
  HAL_GPIO_WritePin(LED4_GPIO_Port, LED4_Pin, (context->state != ROBOT_RUNNING) ? GPIO_PIN_RESET : GPIO_PIN_SET);
}

void RobotUi_Update(RobotContext *context)
{
  char speed_text[12];
  char yaw_text[8];
  if (OLED_IsAvailable() == 0U) return;

  OLED_Clear();
  if (context->role == ROLE_POLICE) {
    OLED_DrawGlyph16(0U, 0U, glyph_jing);
    OLED_DrawGlyph16(17U, 0U, glyph_cha);
  } else {
    OLED_DrawGlyph16(0U, 0U, glyph_tu);
    OLED_DrawGlyph16(17U, 0U, glyph_fei);
  }

  if (context->state == ROBOT_RUNNING) OLED_DrawText6x8(42U, 4U, "RUN");
  else if (context->state == ROBOT_PAUSED) OLED_DrawText6x8(42U, 4U, "PAUSE");
  else OLED_DrawText6x8(42U, 4U, "READY");

  FormatSpeed('L', context->left_speed_cps, speed_text);
  OLED_DrawText6x8(0U, 19U, speed_text);
  FormatSpeed('R', context->right_speed_cps, speed_text);
  OLED_DrawText6x8(0U, 29U, speed_text);
  FormatYaw(yaw_text);
  OLED_DrawText6x8(78U, 19U, yaw_text);
  OLED_DrawText6x8(78U, 29U, (SensorService_IsAvailable() != 0U) ? "MPU OK" : "MPU ERR");
  OLED_DrawText6x8(0U, 43U, "K1 ROLE K2 RUN");
  OLED_DrawText6x8(0U, 54U, "K3 PAUSE K4 RST");
  OLED_Update();
}

/* @efw.function type=system.action label="就绪界面" */
void RobotUi_EfwReady(void)
{
  RobotContext *context = RobotContext_Global();
  RobotUi_UpdateLeds(context);
  RobotUi_Update(context);
}

/* @efw.function type=ui.service label="蜂鸣器服务" */
void RobotUi_EfwService(void)
{
  RobotUi_ServiceBuzzer(RobotContext_Global());
  OLED_Service();
}

/* @efw.function type=ui.display label="OLED 刷新" */
void RobotUi_EfwUpdate(void)
{
  RobotUi_Update(RobotContext_Global());
}
