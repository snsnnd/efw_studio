/**
 * @file    efw_user_config.h
 * @brief   EFW 用户裁剪配置 —— 按项目选择需要编译的模块、算法与驱动
 *
 * 生效方式（二选一）：
 *   1. 直接编辑本文件（默认路径，适合单工程）
 *   2. 编译选项 -DEFW_USER_CONFIG="my_config.h" 指定任意路径
 *      （适合多工程 / efw_studio 自动生成，本文件保持不动）
 *
 * 写法约定：
 *   - 本文件在库默认值之前被包含，因此这里用 #define 直接赋值即可；
 *     未出现的宏自动沿用库默认值，不需要写全。
 *   - 1 = 编译进固件，0 = 完全剔除（不占 ROM/RAM，也无运行期开销）。
 *   - efw_studio 生成配置时只需覆写需要改动的宏，其余保持缺省。
 *
 * 下面全部注释掉即为默认配置（全功能）。取消注释并改值即可裁剪。
 */

#ifndef EFW_USER_CONFIG_H
#define EFW_USER_CONFIG_H

/* ============================ 模块开关 ============================ */

/* 硬件抽象层注册表；其余 IO 相关模块都依赖它，通常保持 1。 */
/* #define EFW_ENABLE_HAL              1 */

/* 通信层注册表（协议帧、链路管理）。 */
/* #define EFW_ENABLE_COMM             1 */

/* Module 生命周期注册表；使用 efw_app_* 时必须为 1。 */
/* #define EFW_ENABLE_MODULE           1 */

/* 调度器；使用 efw_app_step 定时推进时必须为 1。 */
/* #define EFW_ENABLE_SCHEDULER        1 */

/* 传感器 / 执行器注册表。 */
/* #define EFW_ENABLE_SENSOR           1 */
/* #define EFW_ENABLE_ACTUATOR         1 */

/* 算法注册表：只管理实例，不含具体算法实现。 */
/* #define EFW_ENABLE_ALGORITHM        1 */

/* 状态机。 */
/* #define EFW_ENABLE_STATE_MACHINE    1 */

/* 事件队列。 */
/* #define EFW_ENABLE_EVENT            1 */

/* 命令台（注册 / 分发）。 */
/* #define EFW_ENABLE_COMMAND          1 */

/* mailbox / channel / 异步 IO 原语。 */
/* #define EFW_ENABLE_ASYNC_IO         1 */

/* STM32 HAL 适配层；要求 EFW_ENABLE_HAL=1。 */
/* #define EFW_ENABLE_HAL_STM32        1 */

/* ========================== 内置算法实现 ========================== */

/* 下列开关只控制实现文件是否编译，与 EFW_ENABLE_ALGORITHM（注册表）无关：
 * 注册表关闭时仍可单独保留某个算法实现供直接调用。 */

/* PID 控制器。 */
/* #define EFW_ENABLE_ALGO_PID                     1 */

/* 滑动均值滤波。 */
/* #define EFW_ENABLE_ALGO_MOVING_AVG              1 */

/* 一阶低通滤波。 */
/* #define EFW_ENABLE_ALGO_LOW_PASS                1 */

/* 斜坡发生器。 */
/* #define EFW_ENABLE_ALGO_RAMP                    1 */

/* 编码器测速。 */
/* #define EFW_ENABLE_ALGO_ENCODER_SPEED           1 */

/* 姿态互补滤波；会调用 sinf/cosf，拉入浮点数学库，单项约 5.8KB。 */
/* #define EFW_ENABLE_ALGO_ATTITUDE_COMPLEMENTARY  1 */

/* ========================== 内置设备驱动 ========================== */

/* #define EFW_ENABLE_SENSOR_LINE_TRACKING         1 */
/* #define EFW_ENABLE_SENSOR_IMU                   1 */
/* #define EFW_ENABLE_SENSOR_ENCODER               1 */
/* #define EFW_ENABLE_SENSOR_ULTRASONIC            1 */
/* #define EFW_ENABLE_SENSOR_CUSTOM                1 */
/* #define EFW_ENABLE_ACTUATOR_MOTOR                1 */

/* ============================ 容量上限 ============================ */

/* 每个注册表的槽位数；按实际实例数收紧可省 RAM（每槽一个指针）。 */
/* #define EFW_MAX_HALS                16 */
/* #define EFW_MAX_COMMS               16 */
/* #define EFW_MAX_MODULES             32 */
/* #define EFW_MAX_SENSORS             32 */
/* #define EFW_MAX_ACTUATORS           16 */
/* #define EFW_MAX_ALGOS               16 */
/* #define EFW_MAX_STATE_MACHINES       8 */
/* #define EFW_MAX_SCHEDULER_TASKS     16 */

/* 每个 Sensor/Actuator 除主 IO 外可绑定的附加 IO 数量。 */
/* #define EFW_MAX_DEVICE_EXTRA_IO      2 */

#endif /* EFW_USER_CONFIG_H */
