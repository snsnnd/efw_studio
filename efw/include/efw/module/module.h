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
 *             → 逐个调用 efw_module_stop("name")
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
#if EFW_ENABLE_SCHEDULER
#include "efw/core/scheduler.h"
#endif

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
 * @field schedule 可选的 Module-owned Scheduler 策略；start 时若无 bridge，
 *                 自动复制策略并注册，成功启动后恢复执行；旧初始化可省略。
 *                 也可在 start 前显式注册 bridge 来覆盖此策略。
 * @field fault 可选的 Module-owned fault observer；旧初始化可省略
 *
 * The registry borrows the complete `ops` object; it does not copy the
 * descriptor. `ops`, its `name`, `ctx`, callbacks, optional `schedule`, and
 * optional `fault` must remain valid until the Module is unregistered. A
 * caller-owned pointer pool passed to `efw_module_registry_init_pool()` has
 * the same lifetime as the registry configuration.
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
#if EFW_ENABLE_SCHEDULER
    const efw_scheduler_task_config_t *schedule; /**< 可选的静态调度策略 */
#endif
    efw_module_fault_fn_t fault; /**< 可选的生命周期/轮询故障 owner */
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

#if EFW_ENABLE_SCHEDULER
/** @brief Module 兼容名称；实际策略类型由 Scheduler 统一定义。 */
typedef efw_scheduler_task_config_t efw_module_schedule_def_t;
#endif

/* ====== 模块生命周期 API ====== */

/**
 * @brief 使用默认静态池清空模块注册表。
 *
 * A populated registry cannot be reset in the same lifecycle epoch; first
 * unregister its Modules and Scheduler bridges. A new `efw_init()` epoch may
 * reset the old table as part of startup.
 */
efw_status_t efw_module_registry_init(void);
/** @brief 使用调用方提供的指针池清空模块注册表；同 epoch 的非空表返回 EFW_ERR_BUSY。 */
efw_status_t efw_module_registry_init_pool(const efw_module_ops_t **pool, size_t capacity);
/** @brief 注册模块，并按 priority 插入排序表。 */
efw_status_t efw_module_register(const efw_module_ops_t *ops);
/** @brief 按名称查找模块。 */
efw_status_t efw_module_get(const char *name, const efw_module_ops_t **out_ops);
/** @brief 在配置阶段把模块名称解析为 numeric handle。 */
efw_status_t efw_module_get_handle(const char *name, efw_module_handle_t *out_handle);
/** @brief 按 numeric handle 获取模块描述，不执行字符串查找。 */
efw_status_t efw_module_get_by_handle(efw_module_handle_t handle, const efw_module_ops_t **out_ops);
/** @brief 按名称获取模块运行阶段。 */
efw_status_t efw_module_get_state(const char *name,
                                  efw_module_lifecycle_state_t *out_state);
/** @brief 按 numeric handle 获取模块运行阶段。 */
efw_status_t efw_module_get_state_handle(efw_module_handle_t handle,
                                         efw_module_lifecycle_state_t *out_state);
/** @brief 移除模块指针，不调用 stop 或释放资源；被 Scheduler task 借用时返回 EFW_ERR_BUSY。 */
efw_status_t efw_module_unregister(const char *name);
/** @brief 返回已注册模块数量。 */
size_t efw_module_count(void);
/** @brief 遍历已按优先级排序的模块。 */
typedef void (*efw_module_enumerate_fn)(const efw_module_ops_t *ops, void *user);
void efw_module_enumerate(efw_module_enumerate_fn fn, void *user);

/** @brief 配置 Module fault owner 到 backend action 的注册表级路由。 */
efw_status_t efw_module_set_fault_policy(const efw_platform_fault_policy_t *policy);

/**
 * @brief 配置 Module -> Module 依赖边。
 *
 * dependent 会在批量 init/start/poll 中排在 dependency 之后；依赖边必须
 * 在两个 Module 仍处于 REGISTERED 阶段时添加，环依赖会被拒绝。
 * init 要求依赖处于 INITIALIZED/STARTED，start 要求依赖处于 STARTED；
 * 不满足时返回 EFW_ERR_NOT_READY，不调用该模块回调。单模块/handle API 同样适用。
 * Scheduler bridge 也使用此拓扑序（独立模块按 priority/注册顺序）；只约束
 * 同轮到期任务的先后，不改变各自周期，也不强制本轮执行未到期的依赖。
 */
efw_status_t efw_module_add_dependency(const char *dependent_name,
                                       const char *dependency_name);
/** @brief 移除一条 Module -> Module 依赖边。 */
efw_status_t efw_module_remove_dependency(const char *dependent_name,
                                          const char *dependency_name);

#if EFW_ENABLE_SCHEDULER
/**
 * @brief 将 Module 的 poll 回调注册为同名 Scheduler task。
 *
 * Scheduler task 借用 Module 描述和名称；依赖图会阻止 Module 在该 task
 * 注销前被移除。可通过 Module-owned API 查询或解除该 bridge；解除
 * Scheduler task 后，Module 才可安全注销。Module 内部保存该 bridge 的
 * numeric handle，运行期控制不再依赖名称反查；注册表排序不会使绑定失效。
 * Bridge 在 Module 到达 STARTED 前保持暂停，stop 前暂停，避免 Scheduler
 * 绕过 Module 生命周期。注册 bridge 后，Scheduler 独占该 Module 的 poll
 * 执行；`schedule` 参数为空时使用 Module ops 自带的策略。
 * 每个 bridge 的完整 Scheduler task descriptor 由 Module 注册表静态持有，
 * 不使用临时堆对象；显式 schedule 仅作为兼容覆盖，不修改 Module ops。
 * 配有 ops.schedule 的 Module 在 start 时自动创建缺失的 bridge；自动创建
 * 仍要求 CONFIGURING，因此应在 FROZEN 前 start，或提前显式注册 bridge。
 * 注册失败会阻止 start 回调；start 回调失败时 bridge 保持暂停，允许重试。
 * 已存在的 bridge 不会被 start 覆盖；重复显式注册仍返回 EFW_ERR_ALREADY_EXISTS。
 * 启动后若需 handle，请调用 get_scheduler_task_handle 而非再次注册。
 */
efw_status_t efw_module_register_scheduler_task(const char *name,
                                                 const efw_module_schedule_def_t *schedule,
                                                 efw_scheduler_handle_t *out_handle);
/** @brief 获取由 Module 创建的 Scheduler bridge handle。 */
efw_status_t efw_module_get_scheduler_task_handle(const char *name,
                                                  efw_scheduler_handle_t *out_handle);
/** @brief 仅解除由 Module 创建的 Scheduler bridge，不移除 Module。 */
efw_status_t efw_module_unregister_scheduler_task(const char *name);
#endif

/* 单模块操作：按名称操作指定模块 */
/** @brief 调用指定模块的 init；空回调视为成功。 */
efw_status_t efw_module_init(const char *name);
/** @brief 按 numeric handle 调用模块 init。 */
efw_status_t efw_module_init_handle(efw_module_handle_t handle);
/** @brief 调用指定模块的 start；空回调视为成功。 */
efw_status_t efw_module_start(const char *name);
/** @brief 按 numeric handle 调用模块 start。 */
efw_status_t efw_module_start_handle(efw_module_handle_t handle);
/** @brief 调用指定模块的 stop；空回调视为成功。 */
efw_status_t efw_module_stop(const char *name);
/** @brief 按 numeric handle 调用模块 stop。 */
efw_status_t efw_module_stop_handle(efw_module_handle_t handle);
/** @brief 调用指定模块的 poll；空回调视为成功。 */
efw_status_t efw_module_poll(const char *name);
/** @brief 按 numeric handle 调用模块 poll。 */
efw_status_t efw_module_poll_handle(efw_module_handle_t handle);

/* 批量操作：依赖优先，priority 作为独立模块的稳定 tie-breaker。 */
/** @brief 按拓扑序 init；返回第一个错误，跳过依赖未就绪的下游，继续无关模块。 */
efw_status_t efw_module_init_all(void);
/** @brief 按拓扑序 start；返回第一个错误，跳过依赖未启动的下游，继续无关模块。 */
efw_status_t efw_module_start_all(void);
/** @brief 按稳定拓扑序调用全部 poll，返回第一个错误但继续遍历。 */
efw_status_t efw_module_poll_all(void);
/** @brief 按反拓扑序停止全部模块，返回第一个错误但继续遍历。 */
efw_status_t efw_module_stop_all(void);

/** @brief 统计指定模块类型的数量。 */
size_t efw_module_count_by_type(efw_module_type_t type);

#endif
