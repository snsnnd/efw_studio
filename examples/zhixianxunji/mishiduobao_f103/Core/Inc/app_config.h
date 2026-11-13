#ifndef APP_CONFIG_H
#define APP_CONFIG_H

/* ==================== 硬件方向设置 ==================== */
#define LINE_ACTIVE_STATE      GPIO_PIN_RESET
#define LEFT_MOTOR_SIGN        1   /* 左电机方向：方向相反时改为 -1 */
#define RIGHT_MOTOR_SIGN       -1   /* 右电机方向：方向相反时改为  1 */
#define LEFT_ENCODER_SIGN       1  /* 左轮编码器接TIM2(PA0/PA1)，前进时速度为正数 */
#define RIGHT_ENCODER_SIGN     -1  /* 右轮编码器接TIM4(PB6/PB7)，前进时速度为正数 */

/* TIM3 PWM频率为1kHz，PWM允许范围为0～999。 */
#define PWM_MAX                999  /* 电机最大PWM限幅 */

/* ==================== 纯差速PWM控制 ==================== */

/*
 * 直行基础PWM。纯差速模式下，编码器只负责显示和VOFA监测，
 * 不再参与PWM计算；需要调整直行速度时直接修改这两个参数。
 */

/*
     最稳参数
	 400
	 400
     12 10 7 5 8 14


*/

/*
 * ==================== 差速循迹调车参数 ====================
 * 调车时优先修改这一区域，不需要改FollowLine()控制逻辑。
 */

/*
 * ==================== 六路循迹差速算法 ====================
 * 传感器位置权重：L3=-5，L2=-3，L1=-1，R1=+1，R2=+3，R3=+5。
 * 六路都没有黑线时：左右轮使用基础速度直行。
 * 左侧检测到黑线时：左轮减速、右轮加速，小车向左转。
 * 右侧检测到黑线时：左轮加速、右轮减速，小车向右转。
 * LINE_DIFF_CPS_PER_LEVEL：每1级位置权重产生的单轮速度增减量。
 * LINE_DIFF_MAX_CPS：最大单轮速度增减量，防止转向过猛。
 */

/* ==================== MPU6050航向阻尼 ==================== */
#define MPU6050_I2C_ADDRESS_7BIT     0x68U /* AD0为低电平时的I2C地址 */
#define MPU6050_CALIBRATION_SAMPLES  200U  /* 上电零偏校准次数，校准时保持小车静止 */
#define MPU6050_GYRO_Z_SIGN          1     /* 陀螺仪Z轴方向；修正方向错误时改为-1 */
#define MPU_YAW_RATE_KD_NUM          1     /* MPU转向阻尼分子，作用类似转向KD */
#define MPU_YAW_RATE_KD_DEN          2000  /* MPU转向阻尼分母；增大分母会减弱修正 */

/* ==================== 工作模式 ==================== */
#define SPEED_TUNE_STRAIGHT_MODE  0 /* 0=启用六路循迹纯差速控制；1=屏蔽循迹用于架空校准 */

/* USART3/PB10输出VOFA+ FireWater数据。 */
#define VOFA_ENABLE              1 /* 1=启用VOFA输出 */
#define VOFA_MODE_WHEEL_SPEED    0 /* CH0=左轮速度，CH1=右轮速度 */
#define VOFA_MODE_LINE_RAW       1 /* CH0~CH5=L3,L2,L1,R1,R2,R3的原始电平 */
#define VOFA_OUTPUT_MODE         VOFA_MODE_WHEEL_SPEED /* 当前调试：CH0=左编码器速度，CH1=右编码器速度 */
#define VOFA_PERIOD_MS          20U /* 六路循迹电平发送周期，20ms=50Hz */
/*
 * VOFA在线差速调参命令（文本发送，末尾加\r\n）：
 * BASE=1000  直行基础速度（同时设置警察/土匪）。
 * DIFF=100   每1级位置权重对应的单轮差速。
 * MAX=500    最大单轮差速修正。
 * MIN=180    内侧轮最低速度。
 * LIMIT=1800 单轮最高目标速度。
 * GET        查看当前参数。
 * 回传CH6~CH14=BASE,DIFF,MAX,MIN,LIMIT,误差,左目标,右目标,命令状态。
 * 状态：1=BASE，2=DIFF，3=MAX，4=MIN，5=LIMIT，6=GET，负数=命令错误。
 */
#define CONTROL_PERIOD_MS      10U  /* 循迹和MPU控制周期 */
#define SPEED_PERIOD_MS        100U /* 编码器速度PI周期 */
#define DISPLAY_PERIOD_MS      200U /* OLED刷新周期 */

/* SSD1306 OLED常用地址；如果模块地址为0x3D，在这里修改。 */
#define OLED_I2C_ADDRESS_7BIT  0x3CU

#endif
