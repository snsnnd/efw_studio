/**
 * @file    runtime.h
 * @brief   Application runtime：按注册表执行初始化、注册、绑定和周期更新
 */

#ifndef EFW_APP_RUNTIME_H
#define EFW_APP_RUNTIME_H

#include "efw/core/common.h"
#include "efw/core/config.h"
#include "efw/core/task.h"
#include "efw/platform/platform.h"
#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER
#include "efw/module/module.h"
#endif

/**
 * @brief Graph/application 输入端口的运行时视图。
 *
 * data 是借用指针；valid 表示 codegen 或应用绑定阶段是否确认该端口可用，
 * expected_size 可用于在复制前做数据契约检查。
 */
typedef struct {
    const char *port;
    const char *contract;
    const char *c_type;
    const void *data;
    uint16_t size;
    uint16_t expected_size;
    uint8_t valid;
} efw_app_input_view_t;

/** @brief 一组同类输入端口及当前选中的端口。 */
typedef struct {
    const efw_app_input_view_t *ports;
    uint8_t count;
    const char *active_port;
} efw_app_multi_input_t;

/** @brief 按端口名在线性表中查找输入视图，不分配内存。 */
static inline const efw_app_input_view_t *efw_app_multi_input_get(const efw_app_multi_input_t *input, const char *port) {
    uint8_t i;
    if (!input || !port) return 0;
    for (i = 0; i < input->count; ++i) {
        const efw_app_input_view_t *item = &input->ports[i];
        const char *a = item->port;
        const char *b = port;
        if (!a) continue;
        while (*a && *b && (*a == *b)) {
            ++a;
            ++b;
        }
        if (*a == '\0' && *b == '\0') return item;
    }
    return 0;
}

/** @brief 应用准备阶段的无参数执行函数；返回错误会中止准备。 */
typedef efw_status_t (*efw_app_step_fn_t)(void);

#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER
/** @brief 函数式应用状态；停止后须重新 prepare，不能直接 start 重启。 */
typedef enum {
    EFW_APP_STATE_EMPTY = 0,
    EFW_APP_STATE_CONFIGURING,
    EFW_APP_STATE_RUNNING,
    EFW_APP_STATE_FAILED,
    EFW_APP_STATE_STOPPING,
    EFW_APP_STATE_STOPPED
} efw_app_state_t;

/**
 * @brief 固定容量的函数式应用；零初始化，不可复制，字段由框架维护。
 *
 * 同一 epoch 只允许一个活动应用。app 在 stop 完成前须保持地址稳定；Module
 * 描述/name/ctx 的借用持续到注销或下一次 prepare/efw_init 清空注册表。
 * 本入口独占 Module/Scheduler 的组装与执行，不与手动 tick/poll/注册混用。
 */
typedef struct {
    uint32_t epoch;
    efw_app_state_t state;
    size_t module_count;
    const efw_module_ops_t *modules[EFW_MAX_MODULES];
    efw_module_handle_t handles[EFW_MAX_MODULES];
    size_t task_count;
    const char *task_names[EFW_MAX_SCHEDULER_TASKS];
} efw_app_t;

/**
 * @brief 初始化 core 并调用平台初始化；活动应用存在时返回 BUSY，不重置它。
 *
 * 初始化顺序（后续步骤都必须在 efw_app_start() 之前完成）：
 *   efw_app_prepare()
 *   → efw_*_registry_init()   // 按需初始化 IO/Device/Compute 层
 *   → efw_*_register()        // 注册对象并解析 handle
 *   → efw_app_add_module()
 *   → efw_app_start()
 *
 * 注意：efw_app_prepare() 会重置 core 注册表，因此必须先调用它再注册。
 */
efw_status_t efw_app_prepare(efw_app_t *app, efw_app_step_fn_t platform_init);
/**
 * @brief 注册模块并配置周期，不执行业务回调；失败撤销本次添加。
 * 周期取自 module->config.period_ms：非 0 接入 Scheduler，0 表示仅管理生命周期。
 * 成功时把模块的 numeric handle 写到 out_handle。只允许 CONFIGURING。
 */
efw_status_t efw_app_add_module(efw_app_t *app, const efw_module_ops_t *module,
                               efw_module_handle_t *out_handle);
/** @brief 两个 handle 须属于本应用；添加依赖并当场检查环。 */
efw_status_t efw_app_add_dependency(efw_app_t *app,
                                   efw_module_handle_t dependent,
                                   efw_module_handle_t dependency);
/**
 * @brief 注册一个由 App 持有的 canonical task descriptor。
 *
 * 仅当前 App、CONFIGURING 阶段可用。descriptor 按值复制；name/fn/ctx 借用，
 * 必须保持到 remove 或 App stop。成功返回后由 efw_app_step 派发。
 */
efw_status_t efw_app_add_task(efw_app_t *app, const efw_task_descriptor_t *task);
/**
 * @brief 注销本 App 注册的任务。
 *
 * 只接受本 App 记录的 name；CONFIGURING/MAINTENANCE/SAFE_STOP 可用，RUNNING
 * 返回 EFW_ERR_INVALID_STATE。未知名称或 Module bridge 名称返回 NOT_FOUND。
 */
efw_status_t efw_app_remove_task(efw_app_t *app, const char *name);
/** @brief 初始化、冻结、启动并进入 RUNNING；失败尝试停止已初始化/启动的模块。 */
efw_status_t efw_app_start(efw_app_t *app);
/** @brief 使用平台时钟推进一次调度，不等待；只能在 RUNNING 中调用。 */
efw_status_t efw_app_step(efw_app_t *app);
/** @brief 逆依赖停止；运行期先禁止 tick，stop 失败可重试；成功后幂等。 */
efw_status_t efw_app_stop(efw_app_t *app);
#endif

/** @brief 应用运行时使用的毫秒单调时钟。 */
typedef uint32_t (*efw_app_time_ms_fn_t)(void *user);

/**
 * @brief 应用阶段追踪回调。
 * duration_ms 为 EFW_APP_TRACE_DURATION_UNKNOWN 时表示无法测量。
 */
typedef void (*efw_app_trace_fn_t)(const char *event, const char *name, efw_status_t status, uint32_t mcu_time_ms, uint32_t duration_ms, void *user);

/**
 * @brief Application-owned observer for registry/runtime boundary faults.
 *
 * phase is borrowed and valid for the callback duration. The optional platform
 * action is attempted before this observer. The observer is synchronous, does
 * not change the operation's return value, and must not retain phase or mutate
 * runtime registration from the callback.
 */
typedef void (*efw_app_fault_fn_t)(const char *phase,
                                   efw_status_t status,
                                   void *user);

/** @brief 表示本次追踪事件没有可用的耗时值。 */
#define EFW_APP_TRACE_DURATION_UNKNOWN 0xFFFFFFFFu

/** @brief 安装/清除应用追踪回调。 */
void efw_app_set_trace_callback(efw_app_trace_fn_t callback, void *user);

/** @brief 安装/清除应用运行时故障回调。 */
void efw_app_set_fault_callback(efw_app_fault_fn_t callback, void *user);

/**
 * @brief 安装/清除应用 fault owner 到 backend action 的静态路由。
 *
 * The setter is allowed before `efw_init()` or during CONFIGURING and rejects
 * mutation after configuration has been frozen.
 *
 * 只有运行时故障（如 EFW_ERR_IO / EFW_ERR_DEADLINE）会触发 backend action；
 * 参数错误、调用顺序错误和容量不足（INVALID/RANGE/FROZEN/BUSY/FULL 等）
 * 只通过返回值和诊断上报，避免调用方 bug 导致整机复位或看门狗。
 *
 * 与 Module/Scheduler 在 registry init 时清零不同，App fault policy 会跨
 * epoch 保留：这是为了支持在 efw_app_prepare()/efw_init() 之前预配置下一次
 * 运行的安全策略。若不希望沿用，显式调用 efw_app_set_fault_policy(NULL)。
 */
efw_status_t efw_app_set_fault_policy(const efw_platform_fault_policy_t *policy);

/** @brief 安装/清除应用时钟；未安装时返回 0。 */
void efw_app_set_time_provider(efw_app_time_ms_fn_t callback, void *user);

/** @brief 读取当前应用时钟。 */
uint32_t efw_app_current_time_ms(void);

/** @brief 使用当前时钟发出一个无耗时扩展字段的追踪事件。 */
void efw_app_trace_event(const char *event, const char *name, efw_status_t status);

/** @brief 发出带显式时间和耗时的追踪事件。 */
void efw_app_trace_event_ex(const char *event, const char *name, efw_status_t status, uint32_t mcu_time_ms, uint32_t duration_ms);

#endif
