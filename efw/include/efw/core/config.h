/**
 * @file    config.h
 * @brief   EFW 框架编译期配置 —— 模块开关 + 容量上限
 *
 * 项目级裁剪请编辑 `efw/include/efw_user_config.h`（或用
 * -DEFW_USER_CONFIG 指定自己的配置）。本文件只定义默认值、依赖校验
 * 和容量断言，未在用户配置中出现的宏一律取这里的默认。
 *
 * 本文件提供两级配置：
 *
 * 【第1级：模块开关 EFW_ENABLE_* (值为 1=启用, 0=禁用)】
 *   控制整个功能模块是否编译。禁用后相关代码通过 #if 被完全剔除，
 *   不占用 ROM/RAM，也不产生任何运行时开销。
 *   适用于资源受限的 MCU（如 STM32F1），可只启用 HAL+SENSOR+ALGO_PID，
 *   禁用 COMM/ACTUATOR/STATE_MACHINE。
 *
 *   各开关含义：
 *     EFW_ENABLE_HAL            → HAL (硬件抽象层) 注册表
 *     EFW_ENABLE_COMM           → COMM (通信层) 注册表
 *     EFW_ENABLE_MODULE         → Module (模块生命周期) 注册表
 *     EFW_ENABLE_SENSOR         → Sensor (传感器) 注册表
 *     EFW_ENABLE_ACTUATOR       → Actuator (执行器) 注册表 — NEW
 *     EFW_ENABLE_ALGORITHM      → Algorithm (算法) 注册表
 *     EFW_ENABLE_ALGO_PID       → PID 控制器算法实现
 *     EFW_ENABLE_ALGO_MOVING_AVG → 滑动均值滤波算法实现
 *     EFW_ENABLE_STATE_MACHINE  → StateMachine (状态机) 注册表
 *     EFW_ENABLE_COMMAND        → 命令台（注册/分发）
 *     EFW_ENABLE_ASYNC_IO       → mailbox / channel / 异步 IO 原语
 *     EFW_ENABLE_HAL_STM32      → STM32 HAL 适配层
 *
 *   依赖关系（被依赖方禁用 → 依赖方自动失效）：
 *     COMM 依赖 HAL    → 若 EFW_ENABLE_HAL=0，COMM 注册时 hal_name 校验返回错误
 *     SENSOR 依赖 HAL/COMM → 同上
 *     ACTUATOR 依赖 HAL/COMM → 同上
 *
 * 【第2级：容量上限 EFW_MAX_* (正整数)】
 *   控制每个注册表最多可注册多少个实例。更大的值 → 更多 RAM 占用。
 *   所有上限均可通过编译器 -D 选项覆写，例如：
 *     gcc -DEFW_MAX_SENSORS=64 -DEFW_MAX_HALS=8 ...
 *
 * 内存占用估算（32 位 ARM，指针 4 字节）：
 *   全部使用默认值时 ≈ (16+16+32+32+16+16+8) * 4 = 544 字节
 *   （仅指针数组本身，不含用户定义的 ops 结构体和上下文数据）
 */

#ifndef EFW_CONFIG_H
#define EFW_CONFIG_H

#include <stdint.h>
#include "efw/core/handle.h"

/* ==================================================================
 *  用户裁剪配置
 *
 *  默认读取库内的 efw/include/efw_user_config.h；
 *  用 -DEFW_USER_CONFIG="my_config.h" 可指定工程自己的配置（studio 走这条）。
 *  用户配置只需写要改的宏，未出现的宏自动取本文件后面的默认值。
 * ================================================================== */
#if defined(EFW_USER_CONFIG)
#include EFW_USER_CONFIG
#else
#include "efw_user_config.h"
#endif

/* ==================================================================
 *  目标内核要求
 *
 *  EFW 使用 C11 原子操作保护注册表并发状态，要求目标核支持原生
 *  LDREX/STREX（ARMv7-M 及以上：Cortex-M3 / M4 / M7）。
 *
 *  ARMv6-M（Cortex-M0 / M0+）没有字节级原子指令，armclang 会把
 *  atomic_* 降级为 __atomic_* 库调用，而 Keil bare-metal 运行时不
 *  提供这些符号，最终在链接期报 8 个 L6218E 未定义符号。
 *  因此在这里提前失败，给出明确原因。
 * ================================================================== */
#if defined(__ARM_ARCH) && (__ARM_ARCH < 7)
#error "EFW requires ARMv7-M or newer (Cortex-M3/M4/M7); Cortex-M0/M0+ lacks lock-free atomics"
#endif

/* ==================================================================
 *  第1级：模块编译开关 (1=启用, 0=禁用)
 *  通过编译器 -D 覆写，例如 -DEFW_ENABLE_COMM=0 禁用通信层
 * ================================================================== */

#ifndef EFW_ENABLE_HAL
#define EFW_ENABLE_HAL 1            /**< HAL 硬件抽象层开关 */
#endif

#ifndef EFW_ENABLE_COMM
#define EFW_ENABLE_COMM 1           /**< COMM 通信层开关 (依赖 HAL) */
#endif

#ifndef EFW_ENABLE_MODULE
#define EFW_ENABLE_MODULE 1         /**< Module 模块生命周期开关 */
#endif

#ifndef EFW_ENABLE_MODULE_MANUAL_POLL
#define EFW_ENABLE_MODULE_MANUAL_POLL 0 /**< 仅测试/旧式手工 pump；生产/生成路径为 0 */
#endif

#ifndef EFW_ENABLE_SENSOR
#define EFW_ENABLE_SENSOR 1         /**< Sensor 传感器设备开关 (依赖 HAL/COMM) */
#endif

#ifndef EFW_ENABLE_SENSOR_LINE_TRACKING
#define EFW_ENABLE_SENSOR_LINE_TRACKING 1
#endif

#ifndef EFW_ENABLE_SENSOR_IMU
#define EFW_ENABLE_SENSOR_IMU 1
#endif

#ifndef EFW_ENABLE_SENSOR_ENCODER
#define EFW_ENABLE_SENSOR_ENCODER 1
#endif

#ifndef EFW_ENABLE_SENSOR_ULTRASONIC
#define EFW_ENABLE_SENSOR_ULTRASONIC 1
#endif

#ifndef EFW_ENABLE_SENSOR_CUSTOM
#define EFW_ENABLE_SENSOR_CUSTOM 1
#endif

#ifndef EFW_ENABLE_ACTUATOR
#define EFW_ENABLE_ACTUATOR 1       /**< Actuator 执行器开关 (依赖 HAL/COMM) */
#endif

#ifndef EFW_ENABLE_ACTUATOR_MOTOR
#define EFW_ENABLE_ACTUATOR_MOTOR 1
#endif

#ifndef EFW_ENABLE_ALGORITHM
#define EFW_ENABLE_ALGORITHM 1      /**< Algorithm 算法注册表开关 */
#endif

#ifndef EFW_ENABLE_ALGO_PID
#define EFW_ENABLE_ALGO_PID 1       /**< PID 控制器算法实现开关 */
#endif

#ifndef EFW_ENABLE_ALGO_MOVING_AVG
#define EFW_ENABLE_ALGO_MOVING_AVG 1 /**< 滑动均值滤波算法实现开关 */
#endif

#ifndef EFW_ENABLE_ALGO_LOW_PASS
#define EFW_ENABLE_ALGO_LOW_PASS 1
#endif

#ifndef EFW_ENABLE_ALGO_RAMP
#define EFW_ENABLE_ALGO_RAMP 1
#endif

#ifndef EFW_ENABLE_ALGO_ENCODER_SPEED
#define EFW_ENABLE_ALGO_ENCODER_SPEED 1
#endif

#ifndef EFW_ENABLE_ALGO_ATTITUDE_COMPLEMENTARY
#define EFW_ENABLE_ALGO_ATTITUDE_COMPLEMENTARY 1
#endif

#ifndef EFW_ENABLE_STATE_MACHINE
#define EFW_ENABLE_STATE_MACHINE 1  /**< StateMachine 状态机注册表开关 */
#endif

#ifndef EFW_ENABLE_EVENT
#define EFW_ENABLE_EVENT 1
#endif

#ifndef EFW_ENABLE_SCHEDULER
#define EFW_ENABLE_SCHEDULER 1
#endif

#ifndef EFW_ENABLE_COMMAND
#define EFW_ENABLE_COMMAND 1        /**< 命令台注册/分发开关 */
#endif

#ifndef EFW_ENABLE_ASYNC_IO
#define EFW_ENABLE_ASYNC_IO 1       /**< mailbox / channel / 异步 IO 原语开关 */
#endif

#ifndef EFW_ENABLE_HAL_STM32
#define EFW_ENABLE_HAL_STM32 1      /**< STM32 HAL 适配层开关 (依赖 HAL) */
#endif

#ifndef EFW_ENABLE_DEBUG
#define EFW_ENABLE_DEBUG 0
#endif

#ifndef EFW_ENABLE_DEBUG_FAST
#define EFW_ENABLE_DEBUG_FAST 0
#endif

#ifndef EFW_ENABLE_DEBUG_ASYNC
#define EFW_ENABLE_DEBUG_ASYNC 0
#endif

#ifndef EFW_ENABLE_DEBUG_RUNTIME
#define EFW_ENABLE_DEBUG_RUNTIME 0
#endif

#ifndef EFW_ENABLE_LITETUNE
#define EFW_ENABLE_LITETUNE 0
#endif


/* ==================================================================
 *  第2级：各注册表最大容量
 *
 *  设计原则：
 *    - 所有注册表使用静态数组（编译期确定大小），不涉及 malloc
 *    - 容量越大 → 内存占用越大（每槽位一个指针，典型 4/8 字节）
 *    - 根据实际 MCU 的 RAM 大小和项目需求调整
 *    - 每个 #ifndef 允许编译器 -D 覆写
 * ================================================================== */

/**
 * @brief HAL 层最大注册数量 (默认 16；G431 profile 为 4)
 *
 * HAL 代表最底层的硬件外设抽象，如 UART1、I2C2、SPI1 等。
 * 一个中型项目通常需要 5~10 个 HAL 实例。
 */
#ifndef EFW_MAX_HALS
#if defined(STM32G431xx)
#define EFW_MAX_HALS 4
#else
#define EFW_MAX_HALS 16
#endif
#endif

/**
 * @brief 通信层最大注册数量 (默认 16)
 *
 * COMM 在 HAL 之上封装通信协议（UART→协议帧，CAN→帧格式等）。
 * 通常每个 HAL 可能对应 0~2 个 COMM，所以与 HAL 容量相同。
 */
#ifndef EFW_MAX_COMMS
#define EFW_MAX_COMMS 16
#endif

/**
 * @brief 模块层最大注册数量 (默认 32)
 *
 * 模块是最上层的业务逻辑单元（驱动封装、后台服务、应用任务）。
 * 容量设为 HAL/COMM 的两倍，因为一个项目通常模块数量 > 硬件设备数量。
 */
#ifndef EFW_MAX_MODULES
#define EFW_MAX_MODULES 32
#endif

/**
 * @brief 传感器设备最大注册数量 (默认 32)
 *
 * 传感器包括循迹模块、IMU、编码器、超声波等。大型机器人项目可能达到 20+。
 */
#ifndef EFW_MAX_SENSORS
#define EFW_MAX_SENSORS 32
#endif

#ifndef EFW_LINE_TRACKING_MAX_CHANNELS
#define EFW_LINE_TRACKING_MAX_CHANNELS 8
#endif

/**
 * @brief 执行器最大注册数量 (默认 16)
 *
 * 执行器包括电机、舵机、继电器、LED 等。中等复杂度项目通常需要 4~12 个。
 */
#ifndef EFW_MAX_ACTUATORS
#define EFW_MAX_ACTUATORS 16
#endif

/* 每个 Sensor/Actuator 除主 IO 外最多可绑定的附加 IO 数量。 */
#ifndef EFW_MAX_DEVICE_EXTRA_IO
#define EFW_MAX_DEVICE_EXTRA_IO 2
#endif

#ifndef EFW_MAX_TOPIC_SUBS
#define EFW_MAX_TOPIC_SUBS 8
#endif

/**
 * @brief 算法实例最大注册数量 (默认 16)
 *
 * 每个算法实例（如 "左轮PID"、"右轮PID"、"陀螺仪滤波"）占用一个槽位。
 * 注意：同一 PID 代码可以注册多个实例（不同 name/ctx/参数），各占一个槽位。
 */
#ifndef EFW_MAX_ALGOS
#define EFW_MAX_ALGOS 16
#endif

/**
 * @brief 状态机最大注册数量 (默认 8)
 *
 * 典型用途：主任务状态机、充电管理状态机、通信协议状态机等。
 * 状态机数量通常较少，8 个已覆盖大多数场景。
 */
#ifndef EFW_MAX_STATE_MACHINES
#define EFW_MAX_STATE_MACHINES 8
#endif

#ifndef EFW_MAX_SCHEDULER_TASKS
/**
 * 调度器静态任务槽位数量。
 *
 * G431 standalone 工程的资源 profile 使用 4 个槽位；普通镜像实际注册
 * 1 个任务，watchdog 测试镜像注册 2 个，LCD 诊断镜像注册 3 个，
 * LiteTune 路径不注册普通 Console 任务。其他平台保持通用默认值 16。
 * 显式的 EFW_MAX_SCHEDULER_TASKS 定义始终优先于该 profile 默认值。
 */
#if defined(STM32G431xx)
#define EFW_MAX_SCHEDULER_TASKS 4
#else
#define EFW_MAX_SCHEDULER_TASKS 16
#endif
#endif

#ifndef EFW_MAX_DEPENDENCY_EDGES
/** 跨注册表依赖边数量上限；边只保存借用名称指针。 */
#if defined(STM32G431xx)
#define EFW_MAX_DEPENDENCY_EDGES 8
#else
#define EFW_MAX_DEPENDENCY_EDGES 64
#endif
#endif

#ifndef EFW_ERROR_HISTORY_SIZE
/** 诊断环形错误历史容量。 */
#define EFW_ERROR_HISTORY_SIZE 4
#endif

#ifndef EFW_EVENT_QUEUE_CAPACITY
/** 事件队列可同时保存的消息数量；必须适配 uint8_t 游标。 */
#define EFW_EVENT_QUEUE_CAPACITY 8
#endif

#ifndef EFW_EVENT_ITEM_MAX_SIZE
/** 单条事件复制到队列中的最大数据字节数。 */
#define EFW_EVENT_ITEM_MAX_SIZE 32
#endif

#ifndef EFW_EVENT_NAME_MAX_LEN
/** 队列事件名称数组大小，包含末尾的 '\0'。 */
#define EFW_EVENT_NAME_MAX_LEN 32
#endif

#if EFW_EVENT_QUEUE_CAPACITY > 255
#error "EFW_EVENT_QUEUE_CAPACITY must fit uint8_t indices"
#endif

#if EFW_ENABLE_COMM && !EFW_ENABLE_HAL
#error "EFW_ENABLE_COMM requires EFW_ENABLE_HAL"
#endif
#if EFW_ENABLE_SENSOR && !EFW_ENABLE_HAL
#error "EFW_ENABLE_SENSOR requires EFW_ENABLE_HAL"
#endif
#if EFW_ENABLE_ACTUATOR && !EFW_ENABLE_HAL
#error "EFW_ENABLE_ACTUATOR requires EFW_ENABLE_HAL"
#endif
#if EFW_ENABLE_HAL_STM32 && !EFW_ENABLE_HAL
#error "EFW_ENABLE_HAL_STM32 requires EFW_ENABLE_HAL"
#endif

#if defined(__STDC_VERSION__) && (__STDC_VERSION__ >= 201112L)
_Static_assert(EFW_EVENT_ITEM_MAX_SIZE >= 4, "EFW_EVENT_ITEM_MAX_SIZE must be >= 4");
_Static_assert(EFW_EVENT_NAME_MAX_LEN >= 2, "EFW_EVENT_NAME_MAX_LEN must be >= 2");
_Static_assert(EFW_EVENT_QUEUE_CAPACITY >= 1, "EFW_EVENT_QUEUE_CAPACITY must be >= 1");
_Static_assert(EFW_EVENT_QUEUE_CAPACITY <= UINT8_MAX, "EFW_EVENT_QUEUE_CAPACITY must fit uint8_t indices");
_Static_assert(EFW_ERROR_HISTORY_SIZE >= 1, "EFW_ERROR_HISTORY_SIZE must be >= 1");
_Static_assert(EFW_ERROR_HISTORY_SIZE <= UINT8_MAX, "EFW_ERROR_HISTORY_SIZE must fit uint8_t indices");
_Static_assert(EFW_MAX_HALS >= 1 && EFW_MAX_HALS <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_HALS must fit numeric handles");
_Static_assert(EFW_MAX_COMMS >= 1 && EFW_MAX_COMMS <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_COMMS must fit numeric handles");
_Static_assert(EFW_MAX_MODULES >= 1 && EFW_MAX_MODULES <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_MODULES must fit numeric handles");
_Static_assert(EFW_MAX_SENSORS >= 1 && EFW_MAX_SENSORS <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_SENSORS must fit numeric handles");
_Static_assert(EFW_MAX_ACTUATORS >= 1 && EFW_MAX_ACTUATORS <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_ACTUATORS must fit numeric handles");
_Static_assert(EFW_MAX_ALGOS >= 1 && EFW_MAX_ALGOS <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_ALGOS must fit numeric handles");
_Static_assert(EFW_MAX_STATE_MACHINES >= 1 && EFW_MAX_STATE_MACHINES <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_STATE_MACHINES must fit numeric handles");
_Static_assert(EFW_MAX_SCHEDULER_TASKS >= 1, "EFW_MAX_SCHEDULER_TASKS must be >= 1");
_Static_assert(EFW_MAX_SCHEDULER_TASKS <= EFW_HANDLE_INDEX_MASK,
               "EFW_MAX_SCHEDULER_TASKS must fit numeric handles");
_Static_assert(EFW_MAX_DEPENDENCY_EDGES >= 1,
               "EFW_MAX_DEPENDENCY_EDGES must be >= 1");
_Static_assert(EFW_MAX_TOPIC_SUBS >= 1, "EFW_MAX_TOPIC_SUBS must be >= 1");
_Static_assert(EFW_LINE_TRACKING_MAX_CHANNELS >= 1 &&
               EFW_LINE_TRACKING_MAX_CHANNELS <= UINT8_MAX,
               "EFW_LINE_TRACKING_MAX_CHANNELS must fit uint8_t counts");
#endif

#endif
