#include "app_config.h"
#include "control_context.h"
#include "main.h"
#include "motor_control.h"
#include "tim.h"

static void MotorSet(int16_t left, int16_t right)
{
  left = (int16_t)((int32_t)left * LEFT_MOTOR_SIGN);
  right = (int16_t)((int32_t)right * RIGHT_MOTOR_SIGN);

  HAL_GPIO_WritePin(STBY_GPIO_Port, STBY_Pin,
                    ((left != 0) || (right != 0)) ? GPIO_PIN_SET : GPIO_PIN_RESET);

  if (left > 0) {
    HAL_GPIO_WritePin(BIN1_GPIO_Port, BIN1_Pin, GPIO_PIN_SET);
    HAL_GPIO_WritePin(BIN2_GPIO_Port, BIN2_Pin, GPIO_PIN_RESET);
  } else if (left < 0) {
    HAL_GPIO_WritePin(BIN1_GPIO_Port, BIN1_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(BIN2_GPIO_Port, BIN2_Pin, GPIO_PIN_SET);
  } else {
    HAL_GPIO_WritePin(BIN1_GPIO_Port, BIN1_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(BIN2_GPIO_Port, BIN2_Pin, GPIO_PIN_RESET);
  }

  if (right > 0) {
    HAL_GPIO_WritePin(AIN1_GPIO_Port, AIN1_Pin, GPIO_PIN_SET);
    HAL_GPIO_WritePin(AIN2_GPIO_Port, AIN2_Pin, GPIO_PIN_RESET);
  } else if (right < 0) {
    HAL_GPIO_WritePin(AIN1_GPIO_Port, AIN1_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(AIN2_GPIO_Port, AIN2_Pin, GPIO_PIN_SET);
  } else {
    HAL_GPIO_WritePin(AIN1_GPIO_Port, AIN1_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(AIN2_GPIO_Port, AIN2_Pin, GPIO_PIN_RESET);
  }

  __HAL_TIM_SET_COMPARE(&htim3, TIM_CHANNEL_4, (left < 0) ? (uint16_t)(-left) : (uint16_t)left);
  __HAL_TIM_SET_COMPARE(&htim3, TIM_CHANNEL_3, (right < 0) ? (uint16_t)(-right) : (uint16_t)right);
}

/* @efw.function type=system.action label="启动 PWM 并停车" */
void MotorControl_EfwInit(void)
{
  ControlContext_Init();
  HAL_TIM_PWM_Start(&htim3, TIM_CHANNEL_3);
  HAL_TIM_PWM_Start(&htim3, TIM_CHANNEL_4);
  MotorSet(0, 0);
}

/* @efw.function type=actuator.motor label="输出左右轮 PWM" */
void Motor_EfwApply(void)
{
  ControlContext *context = ControlContext_Global();
  MotorSet(context->left_pwm, context->right_pwm);
}

/* @efw.function type=system.action label="安全停车" */
void MotorControl_EfwStop(void)
{
  ControlContext *context = ControlContext_Global();
  context->left_pwm = 0;
  context->right_pwm = 0;
  MotorSet(0, 0);
}
