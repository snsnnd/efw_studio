/**
 * @file    runtime.h
 * @brief   Application runtime：按 manifest 执行初始化、注册、绑定和周期更新
 */

#ifndef EFW_APP_RUNTIME_H
#define EFW_APP_RUNTIME_H

#include "efw/core/common.h"
#include "efw/core/config.h"
#include "efw/platform/platform.h"
#if EFW_ENABLE_SCHEDULER
#include "internal/scheduler.h"
#endif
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

/** @brief manifest 各阶段的无参数执行函数；返回错误会中止后续阶段。 */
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
} efw_app_t;

/** @brief 初始化 EFW 并调用平台初始化；活动应用存在时返回 BUSY，不重置它。 */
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
 * @brief Application-owned observer for manifest/runtime boundary faults.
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

/** @brief Studio 生成运行时的初始化入口；没有初始化链时可以为空。 */
typedef void (*efw_app_generated_init_fn_t)(void);

/** @brief Studio 生成运行时的周期入口。 */
typedef void (*efw_app_generated_tick_fn_t)(void);

/**
 * @brief One generated topic exposed through the EFW Event boundary.
 *
 * The descriptor and name are borrowed. `payload_size == 0` denotes a void
 * topic; otherwise topic publish requires the exact configured payload size.
 */
typedef struct {
    uint16_t topic_id;
    const char *name;
    uint16_t payload_size;
} efw_app_generated_topic_descriptor_t;

/**
 * @brief Borrowed generated task/topic descriptors for the EFW boundary.
 *
 * The manifest and descriptor-array pointers are borrowed for the registration
 * call only; the runtime never frees or retains those wrapper objects. After
 * successful task registration, Scheduler has copied each descriptor/config,
 * but the `runtime` object and each task's `name`, `fn`, and `ctx` remain
 * borrowed until the generated tasks are unregistered. Topic metadata is
 * borrowed only for a publish call.
 */
typedef struct {
#if EFW_ENABLE_SCHEDULER
    const efw_scheduler_task_descriptor_t *scheduler_tasks;
#else
    const void *scheduler_tasks;
#endif
    uint16_t scheduler_task_count;
    const efw_app_generated_topic_descriptor_t *topics;
    uint16_t topic_count;
} efw_app_generated_manifest_t;

/**
 * @brief 生成运行时与 EFW 应用边界的最小适配描述。
 *
 * 该适配器负责调用入口和接入应用追踪。旧的单 task API 保留兼容；生成代码
 * 可通过独立 manifest 提供 canonical Scheduler task/topic 描述，并由批量 API
 * 接入 EFW Scheduler/Event。`tick` 仍可作为未绑定 Scheduler 时的兼容入口。
 */
typedef struct {
    efw_app_generated_init_fn_t init;
    efw_app_generated_tick_fn_t tick;
} efw_app_generated_runtime_t;

/**
 * @brief 应用启动阶段清单。
 *
 * 固定顺序为：初始化池 -> 注册平台 HAL -> 注册组件 -> 绑定句柄。所有
 * 指针均可为空；空步骤视为成功跳过。update_1ms 由应用周期性主动调用。
 */
typedef struct {
    efw_app_step_fn_t init_pools;
    efw_app_step_fn_t register_platform;
    efw_app_step_fn_t register_components;
    efw_app_step_fn_t bind_handles;
    efw_app_step_fn_t update_1ms;
} efw_app_manifest_t;

/**
 * @brief 执行 EFW 初始化和 manifest 启动阶段。
 *
 * The whole initialization transaction owns the App Runtime execution guard;
 * recursive or concurrent App Runtime entry returns EFW_ERR_BUSY.
 */
efw_status_t efw_app_init(const efw_app_manifest_t *manifest);

/** @brief 执行 manifest 的 1ms 更新步骤。 */
efw_status_t efw_app_update_1ms(const efw_app_manifest_t *manifest);

/**
 * @brief 调用生成运行时的可选初始化入口。
 *
 * The init callback is non-reentrant with generated tick/update/init entry
 * points and requires a non-RESET runtime lifecycle.
 */
efw_status_t efw_app_generated_init(const efw_app_generated_runtime_t *runtime);

/** @brief 调用生成运行时的周期入口；tick 入口不能为空。 */
efw_status_t efw_app_generated_tick(const efw_app_generated_runtime_t *runtime);

#if EFW_ENABLE_SCHEDULER
/**
 * @brief 将生成运行时作为一个 Scheduler task 注册。
 *
 * runtime 是借用指针，必须在任务注销前保持有效；这是旧兼容路径，period_ms
 * 是整个生成 runtime 的外层 pump 周期。注册后
 * `efw_app_generated_tick(runtime)` 被视为重复 pump，返回 EFW_ERR_BUSY；调用
 * 必须发生在 CONFIGURING 阶段。拥有 task manifest 的新生成代码应使用下方
 * 批量 canonical descriptor API。
 */
efw_status_t efw_app_generated_register_scheduler_task(const efw_app_generated_runtime_t *runtime,
                                                        const char *name,
                                                        uint32_t period_ms,
                                                        efw_scheduler_handle_t *out_handle);

/**
 * @brief Register every borrowed canonical task descriptor owned by a generated runtime.
 *
 * Registration is CONFIGURING-only and is all-or-nothing. Each descriptor gets
 * one Scheduler slot and one binding; a runtime with a registered descriptor
 * set cannot also be directly pumped through `efw_app_generated_tick()`.
 */
efw_status_t efw_app_generated_register_scheduler_tasks(
    const efw_app_generated_runtime_t *runtime,
    const efw_app_generated_manifest_t *manifest);

/** @brief Unregister every Scheduler task bound to a generated runtime. */
efw_status_t efw_app_generated_unregister_scheduler_tasks(
    const efw_app_generated_runtime_t *runtime);
#endif

#if EFW_ENABLE_EVENT
/** @brief Publish a generated topic through the synchronous EFW Event API. */
efw_status_t efw_app_generated_topic_publish(
    const efw_app_generated_manifest_t *manifest,
    uint16_t topic_index,
    const void *data,
    uint16_t size);
#endif

/** @brief 安装/清除应用追踪回调。 */
void efw_app_set_trace_callback(efw_app_trace_fn_t callback, void *user);

/** @brief 安装/清除应用 manifest/runtime fault owner。 */
void efw_app_set_fault_callback(efw_app_fault_fn_t callback, void *user);

/**
 * @brief 安装/清除应用 fault owner 到 backend action 的静态路由。
 *
 * The setter is allowed before `efw_init()` or during CONFIGURING and rejects
 * mutation after configuration has been frozen.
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
