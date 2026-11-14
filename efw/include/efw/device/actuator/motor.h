/**
 * @file    motor.h
 * @brief   电机执行器 —— 差速驱动指令描述
 *
 * 运行期通过 actuator handle（efw_actuator_write_handle 等）访问电机；
 * 本头只保留配置期的差速指令结构体。
 */

#ifndef EFW_ACTUATOR_MOTOR_H
#define EFW_ACTUATOR_MOTOR_H

#include "efw/core/common.h"
#include "efw/device/actuator.h"

/**
 * @brief 差速驱动指令结构体
 *
 * 名称字段仅在配置期解析；运行期通过 actuator handle 访问电机。
 */
typedef struct {
    const char *left_motor;     /**< 左电机注册名称 */
    const char *right_motor;    /**< 右电机注册名称 */
    float base_speed;           /**< 基础巡航速度 (>0) */
    float turn;                 /**< 转向修正量 (正=右转, 负=左转) */
} efw_motor_diff_cmd_t;

#endif
