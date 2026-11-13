#include "app_config.h"
#include "main.h"
#include "motor_control.h"
#include "tim.h"

static int16_t ClampPwm(int32_t value)
{
  if (value > PWM_MAX) return PWM_MAX;
  if (value < -PWM_MAX) return -PWM_MAX;
  return (int16_t)value;
}

static int16_t ClampForwardPwm(int32_t value)
{
  if (value > PWM_MAX) return PWM_MAX;
  if (value < 0) return 0;
  return (int16_t)value;
}

static void MotorOne(GPIO_TypeDef *in1_port, uint16_t in1_pin,
                     GPIO_TypeDef *in2_port, uint16_t in2_pin,
                     uint32_t channel, int16_t command)
{
  uint16_t duty;
  if (command > 0) {
    HAL_GPIO_WritePin(in1_port, in1_pin, GPIO_PIN_SET);
    HAL_GPIO_WritePin(in2_port, in2_pin, GPIO_PIN_RESET);
    duty = (uint16_t)command;
  } else if (command < 0) {
    HAL_GPIO_WritePin(in1_port, in1_pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(in2_port, in2_pin, GPIO_PIN_SET);
    duty = (uint16_t)(-command);
  } else {
    HAL_GPIO_WritePin(in1_port, in1_pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(in2_port, in2_pin, GPIO_PIN_RESET);
    duty = 0U;
  }
  __HAL_TIM_SET_COMPARE(&htim3, channel, duty);
}

static void MotorSet(int16_t left, int16_t right)
{
  left = ClampPwm((int32_t)left * LEFT_MOTOR_SIGN);
  right = ClampPwm((int32_t)right * RIGHT_MOTOR_SIGN);
  HAL_GPIO_WritePin(STBY_GPIO_Port, STBY_Pin,
                    ((left != 0) || (right != 0)) ? GPIO_PIN_SET : GPIO_PIN_RESET);
  MotorOne(BIN1_GPIO_Port, BIN1_Pin, BIN2_GPIO_Port, BIN2_Pin, TIM_CHANNEL_4, left);
  MotorOne(AIN1_GPIO_Port, AIN1_Pin, AIN2_GPIO_Port, AIN2_Pin, TIM_CHANNEL_3, right);
}

static int16_t DifferentialTargetToPwm(int32_t target_cps, int16_t straight_pwm, int32_t target_scale)
{
  int32_t output;
  if ((target_cps <= 0) || (target_scale <= 0)) return 0;
  output = (target_cps * straight_pwm) / target_scale;
  return ClampForwardPwm(output);
}

void MotorControl_Init(void)
{
  HAL_TIM_PWM_Start(&htim3, TIM_CHANNEL_3);
  HAL_TIM_PWM_Start(&htim3, TIM_CHANNEL_4);
}

/* @efw.function type=system.action label="PWM 初始化" */
void MotorControl_EfwInit(void)
{
  MotorControl_Init();
}

void MotorControl_Stop(RobotContext *context)
{
  context->left_target_cps = 0;
  context->right_target_cps = 0;
  context->left_pwm_command = 0;
  context->right_pwm_command = 0;
  MotorSet(0, 0);
}

void MotorControl_Update(RobotContext *context)
{
  context->left_pwm_command = DifferentialTargetToPwm(context->left_target_cps,
                                                       (int16_t)context->left_speed_base_pwm_runtime,
                                                       context->speed_tune_target_cps_runtime);
  context->right_pwm_command = DifferentialTargetToPwm(context->right_target_cps,
                                                        (int16_t)context->right_speed_base_pwm_runtime,
                                                        context->speed_tune_target_cps_runtime);
  MotorSet(context->left_pwm_command, context->right_pwm_command);
}

/* @efw.function type=system.action label="安全停车" */
void MotorControl_EfwStop(void)
{
  MotorControl_Stop(RobotContext_Global());
}

/* @efw.function type=actuator.motor label="电机输出" */
void MotorControl_EfwUpdate(void)
{
  RobotContext *context = RobotContext_Global();
  if (context->state == ROBOT_RUNNING) MotorControl_Update(context);
  else MotorControl_Stop(context);
}
