#ifndef APP_CONFIG_H
#define APP_CONFIG_H

/*
 * 基础循线车配置。
 *
 * 这一版只做“看见线就走、丢线就停”，不做差速转向、PID、编码器闭环或
 * 姿态修正。六路传感器只作为“线上是否有线”的开关使用。
 */
#define LINE_ACTIVE_STATE       GPIO_PIN_RESET
#define LINE_FOLLOW_PWM         400
/* 最简单的比例差速修正：误差每 1 级产生的单轮速度增减。 */
#define LINE_DIFF_PER_LEVEL     60
#define LINE_DIFF_MAX           200
#define PWM_MAX                 999
#define LEFT_MOTOR_SIGN         1
#define RIGHT_MOTOR_SIGN        -1

#endif
