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

/* ====== 运行期 handle 接口（无字符串查找） ====== */

/** @brief 电机指令：speed 必须有限，direction 为 -1/0/1。 */
efw_status_t efw_motor_write_handle(efw_actuator_handle_t handle,
                                    float speed, float direction);
/** @brief 按符号自动拆分速度与方向。 */
efw_status_t efw_motor_set_speed_handle(efw_actuator_handle_t handle, float speed);
/** @brief 停止电机。 */
efw_status_t efw_motor_stop_handle(efw_actuator_handle_t handle);
/** @brief 差速驱动（无速度限制）：left = base + turn, right = base - turn，turn>0 为右转。 */
efw_status_t efw_motor_set_diff_handle(efw_actuator_handle_t left_motor,
                                       efw_actuator_handle_t right_motor,
                                       float base_speed, float turn);
/** @brief 限速差速驱动，每轮速度被钳位到 [min_speed, max_speed]；turn>0 为右转。 */
efw_status_t efw_motor_set_diff_limited_handle(efw_actuator_handle_t left_motor,
                                               efw_actuator_handle_t right_motor,
                                               float base_speed, float turn,
                                               float min_speed, float max_speed);

#endif
