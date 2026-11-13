#include "app.h"
#include "app_config.h"
#include "encoder.h"
#include "line_controller.h"
#include "main.h"
#include "motor_control.h"
#include "robot_context.h"
#include "robot_input.h"
#include "robot_ui.h"
#include "sensor_service.h"
#include "telemetry.h"

static RobotContext robot;

void RobotInput_EfwInit(void);
void SensorService_EfwInit(void);
void SensorService_EfwUpdate(void);
void Encoder_EfwInit(void);
void Encoder_EfwUpdate(void);
void MotorControl_EfwInit(void);
void MotorControl_EfwStop(void);
void MotorControl_EfwUpdate(void);
void LineController_EfwUpdate(void);
void RobotUi_EfwInit(void);
void RobotUi_EfwReady(void);
void RobotUi_EfwService(void);
void RobotUi_EfwUpdate(void);
void Telemetry_EfwInit(void);
void Telemetry_EfwProcess(void);
void Telemetry_EfwUpdate(void);

/* @efw.function type=input.command label="按键命令处理" */
void App_HandleInputEvents(void)
{
  uint8_t events = RobotInput_Poll();

  if ((events & ROBOT_INPUT_ROLE) != 0U) {
    robot.role = (robot.role == ROLE_POLICE) ? ROLE_THIEF : ROLE_POLICE;
    RobotUi_Beep(&robot, 60U);
    RobotUi_UpdateLeds(&robot);
    RobotUi_Update(&robot);
  }
  if ((events & ROBOT_INPUT_START) != 0U) {
    MotorControl_Stop(&robot);
    SensorService_ResetYaw();
    robot.state = ROBOT_RUNNING;
    RobotUi_Beep(&robot, 80U);
    RobotUi_UpdateLeds(&robot);
    RobotUi_Update(&robot);
  }
  if ((events & ROBOT_INPUT_PAUSE) != 0U) {
    robot.state = ROBOT_PAUSED;
    MotorControl_Stop(&robot);
    RobotUi_Beep(&robot, 100U);
    RobotUi_UpdateLeds(&robot);
    RobotUi_Update(&robot);
  }
  if ((events & ROBOT_INPUT_RESET) != 0U) {
    MotorControl_Stop(&robot);
    NVIC_SystemReset();
  }
}

/* @efw.function type=system.action label="上下文初始化"
 * @efw.property name=police_base_cps_runtime label="警察基础速度" type=i32 min=0 max=3000 step=1 unit=CPS
 * @efw.property name=thief_base_cps_runtime label="土匪基础速度" type=i32 min=0 max=3000 step=1 unit=CPS
 * @efw.property name=line_diff_per_level_runtime label="每级差速" type=i32 min=0 max=1000 step=1 unit=CPS
 * @efw.property name=line_diff_max_runtime label="最大差速" type=i32 min=0 max=2000 step=1 unit=CPS
 * @efw.property name=target_cps_min_runtime label="最低目标速度" type=i32 min=0 max=3000 step=1 unit=CPS
 * @efw.property name=target_cps_max_runtime label="最高目标速度" type=i32 min=0 max=4000 step=1 unit=CPS
 * @efw.property name=left_target_trim_cps_runtime label="左轮补偿" type=i32 min=-1000 max=1000 step=1 unit=CPS
 * @efw.property name=right_target_trim_cps_runtime label="右轮补偿" type=i32 min=-1000 max=1000 step=1 unit=CPS
 * @efw.property name=speed_tune_target_cps_runtime label="PWM 速度基准" type=i32 min=1 max=4000 step=1 unit=CPS
 * @efw.property name=left_speed_base_pwm_runtime label="左轮基础 PWM" type=i32 min=0 max=999 step=1
 * @efw.property name=right_speed_base_pwm_runtime label="右轮基础 PWM" type=i32 min=0 max=999 step=1
 */
void App_ContextInit(void)
{
  RobotContext_Init(&robot);
  robot.police_base_cps_runtime = 2000;
  robot.thief_base_cps_runtime = 2000;
  robot.line_diff_per_level_runtime = 100;
  robot.line_diff_max_runtime = 1000;
  robot.target_cps_min_runtime = 180;
  robot.target_cps_max_runtime = 2300;
  robot.left_target_trim_cps_runtime = 0;
  robot.right_target_trim_cps_runtime = 0;
  robot.speed_tune_target_cps_runtime = 2000;
  robot.left_speed_base_pwm_runtime = 292;
  robot.right_speed_base_pwm_runtime = 260;
}

void App_Init(void)
{
  App_ContextInit();
  RobotInput_EfwInit();
  MotorControl_EfwInit();
  Encoder_EfwInit();
  MotorControl_EfwStop();
  SensorService_EfwInit();
  RobotUi_EfwInit();
  RobotUi_EfwReady();
  Telemetry_EfwInit();
}

void App_ServiceTick(void)
{
  Telemetry_EfwProcess();
  RobotUi_EfwService();
}

void App_ControlTick(void)
{
  SensorService_EfwUpdate();
  App_HandleInputEvents();
}

void App_LineControlTick(void)
{
  LineController_EfwUpdate();
}

void App_EncoderTick(void)
{
  Encoder_EfwUpdate();
}

void App_MotorTick(void)
{
  MotorControl_EfwUpdate();
}

void App_DisplayTick(void)
{
  RobotUi_EfwUpdate();
}

void App_TelemetryTick(void)
{
  Telemetry_EfwUpdate();
}
