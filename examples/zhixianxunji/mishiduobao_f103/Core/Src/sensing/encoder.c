#include "app_config.h"
#include "encoder.h"
#include "tim.h"

void Encoder_Init(RobotContext *context)
{
  HAL_TIM_Encoder_Start(&htim2, TIM_CHANNEL_ALL);
  HAL_TIM_Encoder_Start(&htim4, TIM_CHANNEL_ALL);
  __HAL_TIM_SET_COUNTER(&htim2, 0U);
  __HAL_TIM_SET_COUNTER(&htim4, 0U);
  context->left_encoder_previous = 0;
  context->right_encoder_previous = 0;
}

void Encoder_Update(RobotContext *context)
{
  int16_t left_now = (int16_t)__HAL_TIM_GET_COUNTER(&htim2);
  int16_t right_now = (int16_t)__HAL_TIM_GET_COUNTER(&htim4);
  int16_t left_delta = (int16_t)(left_now - context->left_encoder_previous);
  int16_t right_delta = (int16_t)(right_now - context->right_encoder_previous);
  int32_t speed_scale = (int32_t)(1000U / SPEED_PERIOD_MS);

  context->left_encoder_previous = left_now;
  context->right_encoder_previous = right_now;
  context->left_speed_cps = (int32_t)left_delta * LEFT_ENCODER_SIGN * speed_scale;
  context->right_speed_cps = (int32_t)right_delta * RIGHT_ENCODER_SIGN * speed_scale;
}

/* @efw.function type=system.action label="编码器初始化" */
void Encoder_EfwInit(void)
{
  Encoder_Init(RobotContext_Global());
}

/* @efw.function type=sensor.encoder label="编码器采样" */
void Encoder_EfwUpdate(void)
{
  Encoder_Update(RobotContext_Global());
}
