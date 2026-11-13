#ifndef EFW_SCHEDULER_H
#define EFW_SCHEDULER_H
// 调度器模块

#include "efw/core/common.h"
#include "efw/core/handle.h"
#include "efw/platform/platform.h"

#ifndef EFW_MAX_SCHEDULER_TASKS // 最大的调度任务数量
#define EFW_MAX_SCHEDULER_TASKS 16
#endif

/** @brief 一个周期任务的回调；ctx 由注册定义借用。 */
typedef efw_status_t (*efw_task_fn_t)(void *ctx);

/**
 * @brief Scheduler 与 Module 共用的任务调度策略。
 *
 * 该策略不包含 name/callback/context；这些执行描述由 Scheduler task
 * descriptor 或其拥有者提供。Module 可在自己的 ops 中借用一个静态实例，
 * 从而避免为同一个任务维护第二份策略结构。
 */
typedef struct {
    uint32_t period_ms;
    uint32_t deadline_ms;
    uint32_t budget_us;
    uint8_t criticality;
    uint8_t overrun_policy;
    uint8_t callback_failure_policy;
} efw_scheduler_task_config_t;

/**
 * @brief Scheduler 与任务拥有者共用的 canonical 执行 descriptor。
 *
 * name、fn、ctx 都是借用指针；注册时会复制 descriptor 内容，name、fn 和 ctx
 * 仍须在任务注销前保持有效。调度策略集中在 config，Module bridge 和
 * 直接注册的 Scheduler task 不再各自定义一份策略布局。
 */
typedef struct {
    const char *name;
    efw_task_fn_t fn;
    void *ctx;
    efw_scheduler_task_config_t config;
} efw_scheduler_task_descriptor_t;

/** @brief 提供单调递增的毫秒时钟；返回值允许 uint32_t 回绕。 */
typedef uint32_t (*efw_scheduler_time_ms_fn_t)(void *user);

/** @brief 提供单调递增的微秒时钟，用于运行时间统计。 */
typedef uint32_t (*efw_scheduler_time_us_fn_t)(void *user);

/**
 * @brief 兼容旧版的 flat 任务定义。
 *
 * 注册时会按值拷贝一份进调度槽位，因此允许传入栈局部定义（函数返回后依然安全）。
 * name 仍是借用指针：须指向静态/常量字符串，且在任务注销前保持有效。
 * period_ms 是调度周期；deadline_ms/budget_us 为 0 时分别回退到 period_ms
 * 和 period_ms 转换后的微秒值，保持旧版四字段初始化语义。
 * callback_failure_policy 追加在定义末尾，零值保持旧行为：callback
 * 返回错误时当前 tick 失败。
 */
typedef struct {
    const char *name;
    uint32_t period_ms;
    efw_task_fn_t fn;
    void *ctx;
    uint32_t deadline_ms;
    uint32_t budget_us;
    uint8_t criticality;
    uint8_t overrun_policy;
    uint8_t callback_failure_policy;
} efw_scheduler_task_def_t;

/**
 * @brief 任务运行时槽位和统计信息。
 *
 * next_release_ms 使用无符号时间差比较；release_pending 用于 resume 后
 * 让任务在下一次 tick 立即获得一次释放，而不是补跑暂停期间的历史周期。
 */
typedef struct {
    efw_scheduler_task_def_t def;         /* 按值内嵌的任务定义（注册时拷贝） */
    uint32_t next_release_ms;             // 下一次任务释放(触发)的系统时间戳(ms)
    uint32_t last_exec_ms;                // 上一次开始执行的时间戳

    uint32_t run_count;                   // 总触发次数
    uint32_t missed_releases;             // 错过释放计数：调度到来时已经晚于next_release_ms，周期被错过
    uint32_t overrun_count;               // 超限计数：任务运行时长超过 budget_us 或 period_ms
    uint32_t deadline_miss_count;         // 截止期错过计数：启动延迟 + 运行时长超过 deadline_ms
    uint32_t last_deadline_lateness_ms;   // 上一次截止期超时量(ms)
    uint32_t max_deadline_lateness_ms;    // 历史最大截止期超时量(ms)

    uint32_t last_start_lateness_ms;      // 上一次启动延迟：实际启动时刻 − 理论释放时刻(ms)
    uint32_t max_start_lateness_ms;       // 历史最大启动延迟，衡量调度抖动、系统负载
    uint32_t last_jitter_ms;              // 上一次启动迟到相对前一次启动迟到的绝对变化量
    uint32_t max_jitter_ms;               // 历史最大启动迟到变化量

    uint32_t last_runtime_us;             // 上一次任务实际运行耗时(微秒)
    uint32_t max_runtime_us;              // 历史最大运行耗时(us)，用于分析最坏执行时间WCET
    uint32_t last_runtime_cycles;         // 上一次任务运行耗时(cycle counter delta)，无 provider 时为0
    uint32_t max_runtime_cycles;          // 历史最大任务运行耗时(cycle counter delta)

    uint8_t active;                       // 任务激活标志：1=启用参与调度；0=挂起不参与释放判断
    volatile uint8_t release_pending;     // 待释放标记：外部事件触发一次，不补跑暂停期间的周期；由平台临界区保护

    uint32_t callback_failure_count;      // callback 返回非 EFW_OK 的次数
    efw_status_t last_callback_status;    // 最近一次 callback 返回值
    uint32_t escalation_count;            // criticality 强制升级处理次数
} efw_scheduler_slot_t;

/** @brief Numeric scheduler task handle; zero is invalid. */
typedef efw_handle_t efw_scheduler_handle_t;

/** @brief 任务超限时的有界处理策略。 */
typedef enum {
    EFW_SCHEDULER_OVERRUN_RECORD = 0,
    EFW_SCHEDULER_OVERRUN_SKIP_NEXT,
    EFW_SCHEDULER_OVERRUN_FAIL_TICK
} efw_scheduler_overrun_policy_t;

/**
 * @brief 任务关键性等级。
 *
 * SAFETY 任务的 callback 错误以及 deadline/budget 超限会强制升级为
 * FAIL_TICK；其它等级遵循任务自身配置的 policy。
 */
typedef enum {
    EFW_SCHEDULER_CRITICALITY_BEST_EFFORT = 0,
    EFW_SCHEDULER_CRITICALITY_NORMAL,
    EFW_SCHEDULER_CRITICALITY_SAFETY
} efw_scheduler_criticality_t;

/** @brief 任务 callback 返回错误时的有界处理策略。 */
typedef enum {
    /* 保持历史行为：当前 tick 返回 callback 的错误状态。 */
    EFW_SCHEDULER_CALLBACK_FAILURE_FAIL_TICK = 0,
    /* 禁用该任务，但当前 tick 继续执行其余任务。 */
    EFW_SCHEDULER_CALLBACK_FAILURE_PAUSE_TASK,
    /* 记录错误并继续执行；调用方通过 slot 统计读取错误。 */
    EFW_SCHEDULER_CALLBACK_FAILURE_RECORD
} efw_scheduler_callback_failure_policy_t;

/** @brief Scheduler fault event flags delivered to the configured owner. */
typedef enum {
    EFW_SCHEDULER_FAULT_CALLBACK_FAILURE = 1u << 0,
    EFW_SCHEDULER_FAULT_BUDGET_OVERRUN = 1u << 1,
    EFW_SCHEDULER_FAULT_DEADLINE_MISS = 1u << 2,
    EFW_SCHEDULER_FAULT_SAFETY_ESCALATION = 1u << 3
} efw_scheduler_fault_flag_t;

/** @brief Scheduler fault flags that can trigger one platform action. */
#define EFW_SCHEDULER_FAULT_ALL \
    ((uint8_t)(EFW_SCHEDULER_FAULT_CALLBACK_FAILURE | \
               EFW_SCHEDULER_FAULT_BUDGET_OVERRUN | \
               EFW_SCHEDULER_FAULT_DEADLINE_MISS | \
               EFW_SCHEDULER_FAULT_SAFETY_ESCALATION))

/** @brief One bounded Scheduler fault-to-platform-action route. */
typedef struct {
    uint8_t trigger_flags;
    efw_platform_fault_policy_t action;
} efw_scheduler_fault_policy_t;

/**
 * @brief Read-only fault event; pointers are borrowed for the callback duration.
 *
 * A fault handler observes policy failures without changing the Scheduler tick
 * result. `action_status` is the result of the optional backend action, or
 * EFW_OK when no action was selected. `SAFETY_ESCALATION` means the Scheduler
 * forced FAIL_TICK regardless of the task's configured callback/overrun policy.
 */
typedef struct {
    const efw_scheduler_slot_t *slot;
    efw_status_t status;
    uint32_t now_ms;
    uint8_t flags;
    efw_status_t action_status;
} efw_scheduler_fault_event_t;

/** @brief Application-owned observer/owner for Scheduler fault escalation. */
typedef void (*efw_scheduler_fault_fn_t)(
    const efw_scheduler_fault_event_t *event,
    void *user);

/** @brief 遍历任务槽位的回调；回调期间不应修改调度器。 */
typedef void (*efw_scheduler_enumerate_fn)(const efw_scheduler_slot_t *slot, void *user);
// 注册回调函数
// 只要满足void回参，const efw_scheduler_slot_t *slot, void *user传参，都是efw_scheduler_enumerate_fn类型函数

/**
 * @brief 调度器追踪回调。
 * event 当前为 scheduler.task.begin 或 scheduler.task.end。
 */
typedef void (*efw_scheduler_trace_fn_t)(const char *event,
                                         const efw_scheduler_slot_t *slot,
                                         efw_status_t status,
                                          uint32_t now_ms,
                                          void *user);

/**
 * @brief 清空任务槽位并进入可注册状态。
 *
 * 同一生命周期内显式重置 Scheduler 也会移除由任务表拥有的依赖边；正常
 * `efw_init()` 的新 epoch 则由总初始化流程清空依赖图。
 */
efw_status_t efw_scheduler_init(void);

/** @brief 注册 canonical task descriptor；默认首次释放时间为当前基准加一个周期。 */
efw_status_t efw_scheduler_register_descriptor(
    const efw_scheduler_task_descriptor_t *task);

/** @brief 注册 canonical task descriptor 并指定首次释放绝对时间。 */
efw_status_t efw_scheduler_register_descriptor_at(
    const efw_scheduler_task_descriptor_t *task,
    uint32_t first_release_ms);

/** @brief 注册任务；默认首次释放时间为当前基准时间加一个周期。 */
efw_status_t efw_scheduler_register(const efw_scheduler_task_def_t *task);

/** @brief 注册任务并显式指定首次释放的绝对毫秒时间。 */
efw_status_t efw_scheduler_register_at(const efw_scheduler_task_def_t *task, uint32_t first_release_ms);

/**
 * @brief 注销任务；与所有任务表写操作一样，tick/enumerate 期间不可调用。
 *
 * 任务表采用单写者规则：register/unregister/pause/resume 和配置回调与
 * tick/enumerate 互斥；冲突时返回 EFW_ERR_NOT_READY。任务表写入还与
 * `request_release()` 共用平台临界区，避免 ISR/运行上下文在注销或重置时
 * 解析到半清理的 handle。
 */
efw_status_t efw_scheduler_unregister(const char *name);

/** @brief 暂停任务但保留其统计信息。 */
efw_status_t efw_scheduler_pause(const char *name);

/** @brief 恢复任务，并在下一次 tick 立即释放一次。 */
efw_status_t efw_scheduler_resume(const char *name);

/**
 * @brief 推进一次调度。
 *
 * 没有时间提供者时 elapsed_ms 被作为本次 tick 的增量并累加成虚拟绝对时间；
 * 有 time_ms 提供者时该参数仅作为兼容性占位，实际时间来自回调。每个到期
 * 任务本次最多执行一次，被跳过的周期累加到 missed_releases。
 */
efw_status_t efw_scheduler_tick(uint32_t elapsed_ms);

/** @brief 返回当前已注册任务数；仅允许从 task context 查询。 */
uint32_t efw_scheduler_task_count(void);

/** @brief 按名称获取只读运行时槽位；仅允许从 task context 查询。 */
efw_status_t efw_scheduler_get(const char *name, const efw_scheduler_slot_t **out_slot);
/** @brief 在配置阶段把任务名称解析为 numeric handle。 */
efw_status_t efw_scheduler_get_handle(const char *name, efw_scheduler_handle_t *out_handle);
/** @brief 按 numeric handle 获取只读运行时槽位，不执行字符串查找；仅允许从 task context 查询。 */
efw_status_t efw_scheduler_get_by_handle(efw_scheduler_handle_t handle,
                                          const efw_scheduler_slot_t **out_slot);
/** @brief 按 numeric handle 暂停任务。 */
efw_status_t efw_scheduler_pause_handle(efw_scheduler_handle_t handle);
/** @brief 按 numeric handle 恢复任务。 */
efw_status_t efw_scheduler_resume_handle(efw_scheduler_handle_t handle);
/**
 * @brief 请求任务在下一次可调度机会释放一次。
 *
 * 该接口只设置一个有界 pending 标志，不执行任务回调，也不进行字符串查找；
 * 适合由外部事件或 ISR 调用。CONFIGURING/FROZEN/RUNNING 可请求，
 * MAINTENANCE/SAFE_STOP 拒绝。目标平台必须提供可从该上下文使用的临界区和
 * 内存屏障实现。
 */
efw_status_t efw_scheduler_request_release(efw_scheduler_handle_t handle);

/**
 * @brief 遍历当前任务；遍历期间注册、注销和控制操作会被拒绝。
 *
 * `efw_scheduler_request_release()` 是唯一允许从运行上下文并发写入任务
 * 状态的接口，其 pending 标志由平台临界区和内存屏障保护。
 */
void efw_scheduler_enumerate(efw_scheduler_enumerate_fn callback, void *user);

/**
 * @brief 设置时间源。
 * 必须在注册任务前设置；传 NULL 表示回退到 tick 参数/不统计微秒运行时间。
 * 若平台提供 cycle counter，Scheduler 优先使用它统计 runtime；time_us 仅作为
 * 没有 cycle counter 时的兼容回退。cycle counter 的采样开销不从 runtime 中扣除，
 * 每次实际执行的任务恰好采样一次开始和一次结束；将平台 counter 留空即可禁用。
 */
efw_status_t efw_scheduler_set_time_providers(efw_scheduler_time_ms_fn_t time_ms,
                                               efw_scheduler_time_us_fn_t time_us,
                                               void *user);

/**
 * @brief Configure the fault owner during CONFIGURING.
 *
 * The handler runs synchronously while Scheduler owns the tick writer boundary;
 * it must not mutate Scheduler task tables or retain the event/slot pointers.
 * Passing NULL clears the handler.
 */
efw_status_t efw_scheduler_set_fault_handler(efw_scheduler_fault_fn_t handler,
                                              void *user);

/**
 * @brief Configure one Scheduler fault-to-platform-action route.
 *
 * The route is configuration-only. Passing NULL, or a disabled action,
 * clears it. When enabled, one action is attempted for each fault event whose
 * flags overlap trigger_flags. The action result is exposed in the fault event
 * and does not replace the Scheduler's existing tick policy result.
 */
efw_status_t efw_scheduler_set_fault_policy(const efw_scheduler_fault_policy_t *policy);

/**
 * @brief 设置追踪回调；传 NULL 可关闭追踪。
 *
 * 只能在 CONFIGURING 阶段调用；tick/enumerate 或 trace callback 内调用会被
 * 忽略，保持当前派发的 callback 稳定到事件返回。
 */
void efw_scheduler_set_trace_callback(efw_scheduler_trace_fn_t callback, void *user);

#endif
