#ifndef EFW_CORE_TASK_H
#define EFW_CORE_TASK_H

#include "efw/core/common.h"

/** @brief 任务关键性等级；SAFETY 会强制升级超限与 callback 错误处理。 */
typedef enum {
    EFW_TASK_CRITICALITY_BEST_EFFORT = 0,
    EFW_TASK_CRITICALITY_NORMAL,
    EFW_TASK_CRITICALITY_SAFETY
} efw_task_criticality_t;

/** @brief 任务超限时的有界处理策略。 */
typedef enum {
    EFW_TASK_OVERRUN_RECORD = 0,
    EFW_TASK_OVERRUN_SKIP_NEXT,
    EFW_TASK_OVERRUN_FAIL_TICK
} efw_task_overrun_policy_t;

/** @brief 任务 callback 返回错误时的有界处理策略。 */
typedef enum {
    EFW_TASK_CALLBACK_FAILURE_FAIL_TICK = 0,
    EFW_TASK_CALLBACK_FAILURE_PAUSE_TASK,
    EFW_TASK_CALLBACK_FAILURE_RECORD
} efw_task_callback_failure_policy_t;

/**
 * @brief Scheduler 与所有任务拥有者共享的唯一策略定义。
 *
 * period_ms 为 0 表示该任务只参与生命周期管理；非 0 时由 Scheduler 调度。
 * name/callback/context 属于执行 descriptor，不放在策略里。
 */
typedef struct {
    uint32_t period_ms;
    uint32_t deadline_ms;
    uint32_t budget_us;
    uint8_t criticality;
    uint8_t overrun_policy;
    uint8_t callback_failure_policy;
} efw_task_config_t;

/** @brief 一个周期任务的回调；ctx 由 descriptor 借用。 */
typedef efw_status_t (*efw_task_fn_t)(void *ctx);

/**
 * @brief Scheduler 与所有任务拥有者共用的 canonical 执行 descriptor。
 *
 * name、fn、ctx 都是借用指针；注册时复制 descriptor 内容，name、fn 和 ctx
 * 仍须在任务注销前保持有效。策略集中在 config，不另建第二份字段表。
 */
typedef struct {
    const char *name;
    efw_task_fn_t fn;
    void *ctx;
    efw_task_config_t config;
} efw_task_descriptor_t;

/* 兼容现有生成代码、测试和公开文档中的 Module 前缀枚举名。 */
#define EFW_MODULE_CRITICALITY_BEST_EFFORT EFW_TASK_CRITICALITY_BEST_EFFORT
#define EFW_MODULE_CRITICALITY_NORMAL EFW_TASK_CRITICALITY_NORMAL
#define EFW_MODULE_CRITICALITY_SAFETY EFW_TASK_CRITICALITY_SAFETY
#define EFW_MODULE_OVERRUN_RECORD EFW_TASK_OVERRUN_RECORD
#define EFW_MODULE_OVERRUN_SKIP_NEXT EFW_TASK_OVERRUN_SKIP_NEXT
#define EFW_MODULE_OVERRUN_FAIL_TICK EFW_TASK_OVERRUN_FAIL_TICK
#define EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK EFW_TASK_CALLBACK_FAILURE_FAIL_TICK
#define EFW_MODULE_CALLBACK_FAILURE_PAUSE_TASK EFW_TASK_CALLBACK_FAILURE_PAUSE_TASK
#define EFW_MODULE_CALLBACK_FAILURE_RECORD EFW_TASK_CALLBACK_FAILURE_RECORD

#endif
