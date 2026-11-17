/**
 * @file    module.h
 * @brief   Module (模块生命周期层) 注册表接口
 *
 * 本层管理软件模块的完整生命周期。模块是最高层次的抽象，代表一个
 * 有独立功能的软件单元（驱动封装、后台服务、应用任务等）。
 *
 * 模块类型 (efw_module_type_t)：
 *   EFW_MODULE_DRIVER  — 驱动封装模块 (如电机驱动、显示屏驱动)
 *   EFW_MODULE_SERVICE — 后台服务模块 (如日志系统、参数存储服务)
 *   EFW_MODULE_APP     — 应用任务模块 (如循迹任务、避障任务)
 *   EFW_MODULE_CUSTOM  — 自定义类型模块
 *
 * 模块生命周期（四阶段）：
 *   init ──→ start ──→ poll (循环) ──→ stop
 *
 *   ① init  : 模块初始化（分配资源、注册子组件、初始化内部状态）
 *             → 框架提供 efw_module_init_all() 一次性初始化所有模块
 *   ② start : 模块启动（开始运行，使能中断，启动定时器）
 *             → 框架提供 efw_module_start_all() 一次性启动所有模块
 *   ③ poll  : 模块轮询（在主循环中周期性调用，处理数据、更新状态）
 *             → 它是框架的核心运行机制：main 循环中反复调用 efw_module_poll_all()
 *   ④ stop  : 模块停止（关闭中断、释放资源、安全停机）
 *             → 框架提供 efw_module_stop_handle() 按 numeric handle 停止
 *
 * 注意：
 *   所有回调都是可空的——如果某个模块不需要 start 阶段，将其设为 NULL 即可，
 *   module_call 内部会对 NULL 回调返回 EFW_OK 跳过。
 *
 * 模块运行阶段为 REGISTERED -> INITIALIZED -> STARTED -> STOPPED。
 * init/start/stop 是幂等的；失败的回调不会推进阶段。poll 只有在 STARTED
 * 阶段执行，避免 Scheduler bridge 绕过模块生命周期。注册 Scheduler bridge
 * 后，Scheduler 成为该 Module poll 的唯一执行 owner：直接
 * efw_module_poll*() 返回 EFW_ERR_BUSY，批量 efw_module_poll_all() 跳过该
 * Module，防止应用同时 pump 两次。所有 Module poll 和生命周期回调共享
 * 一个非阻塞执行 owner；poll 执行期间再次调用 poll 返回 EFW_ERR_BUSY，
 * poll 期间的 init/start/stop 控制操作返回 EFW_ERR_NOT_READY，生命周期
 * 回调内的同步控制重入返回 EFW_ERR_BUSY，防止形成隐藏执行循环。
 */

#ifndef EFW_MODULE_REGISTRY_H
#define EFW_MODULE_REGISTRY_H

#include "efw/core/common.h"
#include "efw/core/config.h"
#include "efw/core/handle.h"
#include "efw/platform/platform.h"

/**
 * @brief 模块类型枚举
 */
typedef enum {
    EFW_MODULE_DRIVER  = 0, /**< 驱动封装：电机驱动、显示驱动、存储芯片驱动 */
    EFW_MODULE_SERVICE,     /**< 后台服务：日志、参数存储、看门狗喂狗、心跳 */
    EFW_MODULE_APP,         /**< 应用任务：循迹控制、避障决策、遥控解析 */
    EFW_MODULE_CUSTOM       /**< 自定义：不属于以上分类的模块 */
} efw_module_type_t;

/**
 * @brief Module-owned observer for lifecycle/poll callback faults.
 *
 * The phase string is borrowed and valid for the callback duration. The
 * optional registry-level platform action is attempted before this observer.
 * The observer is synchronous, does not change the operation's return value,
 * and must not mutate the Module registry or retain the phase pointer.
 */
typedef void (*efw_module_fault_fn_t)(const char *phase,
                                      efw_status_t status,
                                      void *ctx);

/** @brief 模块关键性等级；SAFETY 会强制升级超限与 callback 错误处理。 */
typedef enum {
    EFW_MODULE_CRITICALITY_BEST_EFFORT = 0,
    EFW_MODULE_CRITICALITY_NORMAL,
    EFW_MODULE_CRITICALITY_SAFETY
} efw_module_criticality_t;

/** @brief 模块轮询超限时的有界处理策略。 */
typedef enum {
    EFW_MODULE_OVERRUN_RECORD = 0,
    EFW_MODULE_OVERRUN_SKIP_NEXT,
    EFW_MODULE_OVERRUN_FAIL_TICK
} efw_module_overrun_policy_t;

/** @brief 模块 poll callback 返回错误时的有界处理策略。 */
typedef enum {
    EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK = 0,
    EFW_MODULE_CALLBACK_FAILURE_PAUSE_TASK,
    EFW_MODULE_CALLBACK_FAILURE_RECORD
} efw_module_callback_failure_policy_t;

/**
 * @brief 模块自带的周期轮询策略。
 *
 * period_ms 为 0 表示该模块只参与生命周期管理，不注册 Scheduler 任务；
 * 非 0 时 framework 以该策略把模块 poll 接入 Scheduler。其余字段与
 * Scheduler 的 canonical 任务策略一致。
 */
typedef struct {
    uint32_t period_ms;
    uint32_t deadline_ms;
    uint32_t budget_us;
    uint8_t criticality;
    uint8_t overrun_policy;
    uint8_t callback_failure_policy;
} efw_module_config_t;

/**
 * @brief 模块操作接口结构体
 *
 * @field name  全局唯一名称 (如 "motor_drv", "logger", "line_tracker")
 * @field type  模块类型 (efw_module_type_t)
 * @field ctx   用户私有上下文 (指向模块内部状态结构体)
 * @field init  初始化回调 (可空)
 *              典型操作：注册子组件、初始化数据结构、设置默认参数
 * @field start 启动回调 (可空)
 *              典型操作：使能外设中断、启动 DMA、开始定时器
 * @field stop  停止回调 (可空)
 *              典型操作：关闭中断、停止 DMA、安全保存参数、进入低功耗
 * @field poll  轮询回调 (可空，但通常需要实现)
 *              在主循环中被反复调用。典型操作：
 *              - 读取传感器 → 运行算法 → 控制执行器
 *              - 检查通信缓冲区 → 解析协议帧 → 更新系统状态
 * @field config 模块自带的周期轮询策略；period_ms 非 0 时 start 会自动注册
 *               Scheduler bridge，成功启动后恢复执行。也可在 start 前显式
 *               注册 bridge 来覆盖此策略。
 * @field fault 可选的 Module-owned fault observer；旧初始化可省略
 *
 * The registry borrows the complete `ops` object; it does not copy the
 * descriptor. `ops`, its `name`, `ctx`, callbacks, `config`, and optional
 * `fault` must remain valid until the Module is unregistered. A caller-owned
 * pointer pool passed to `efw_module_registry_init_pool()` has the same
 * lifetime as the registry configuration.
 */
typedef struct {
    const char *name;       /**< 全局唯一名称 */
    efw_module_type_t type; /**< 模块类型 */
    uint8_t priority;       /**< 轮询优先级 (0=最高, 255=最低, 默认0) */
    void *ctx;              /**< 用户私有上下文 */
    efw_status_t (*init)(void *ctx);   /**< 初始化回调 (可空) */
    efw_status_t (*start)(void *ctx);  /**< 启动回调 (可空) */
    efw_status_t (*stop)(void *ctx);   /**< 停止回调 (可空) */
    efw_status_t (*poll)(void *ctx);   /**< 轮询回调 (可空) */
    efw_module_config_t config;        /**< 周期轮询策略；period_ms==0 仅生命周期 */
    efw_module_fault_fn_t fault;       /**< 可选的生命周期/轮询故障 owner */
} efw_module_ops_t;

/** @brief Numeric module handle; zero is invalid. */
typedef efw_handle_t efw_module_handle_t;

/** @brief Module runtime phase, independent from the global EFW lifecycle. */
typedef enum {
    EFW_MODULE_STATE_REGISTERED = 0,
    EFW_MODULE_STATE_INITIALIZED,
    EFW_MODULE_STATE_STARTED,
    EFW_MODULE_STATE_STOPPED
} efw_module_lifecycle_state_t;


/* ====== 只读状态与统计查询 ====== */

/** @brief 按 numeric handle 获取模块描述，不执行字符串查找。 */
efw_status_t efw_module_get_by_handle(efw_module_handle_t handle,
                                      const efw_module_ops_t **out_ops);
/** @brief 按 numeric handle 获取模块运行阶段。 */
efw_status_t efw_module_get_state_handle(efw_module_handle_t handle,
                                         efw_module_lifecycle_state_t *out_state);
/** @brief 返回已注册模块数量。 */
size_t efw_module_count(void);
/** @brief 遍历已按优先级排序的模块。 */
typedef void (*efw_module_enumerate_fn)(const efw_module_ops_t *ops, void *user);
void efw_module_enumerate(efw_module_enumerate_fn fn, void *user);
/** @brief 统计指定模块类型的数量。 */
size_t efw_module_count_by_type(efw_module_type_t type);

#endif
