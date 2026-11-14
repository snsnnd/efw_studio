#ifndef EFW_LOGIC_H
#define EFW_LOGIC_H

/**
 * @file logic.h
 * @brief 逻辑层：状态机等控制流表达。
 *
 * 逻辑对象是值类型，由主动模块在 poll 中驱动，不参与轮询调度。
 * 状态机上下文完全由调用方持有，框架不保存指针、不提供注册表。
 */

#include "efw/core/common.h"
#include "efw/core/config.h"

#if EFW_ENABLE_STATE_MACHINE

/**
 * @brief 状态定义。
 *
 * 状态对象通常由应用以静态或 const 方式定义，状态机只保存指针，不复制
 * 它的名称和回调。on_enter/on_tick/on_exit 都可以为空；回调返回错误时，
 * 当前状态切换或本次 tick 会停止并把错误交给调用方。
 */
typedef struct {
    const char *name;
    void *ctx;
    efw_status_t (*on_enter)(void *ctx);
    efw_status_t (*on_tick)(void *ctx);
    efw_status_t (*on_exit)(void *ctx);
} efw_state_def_t;

/**
 * @brief 一条状态转移规则。
 *
 * from 为 NULL 表示全局规则，否则只对当前状态匹配；timeout_ms 和
 * condition 任一满足即可触发。priority 越大越优先，数组中同优先级的
 * 后一条规则会覆盖前一条，因此应避免依赖未写明的顺序。
 */
typedef struct {
    const efw_state_def_t *from;
    const efw_state_def_t *to;
    int (*condition)(void);
    efw_status_t (*action)(void);
    uint32_t timeout_ms;
    uint8_t priority;
} efw_sm_transition_t;

/**
 * @brief 状态机实例的可变运行时上下文；由调用方持有。
 *
 * transitions 指向应用提供的静态规则数组，transition_count 是元素个数。
 * elapsed_ms 不由状态机自动读取时钟，必须由应用通过 efw_sm_set_elapsed()
 * 更新时间基准；这样既适合裸机，也适合测试和 RTOS。
 */
typedef struct {
    const char *name;
    const efw_state_def_t *current;
    const efw_sm_transition_t *transitions;
    uint8_t transition_count;
    uint32_t entered_ms;
    uint32_t elapsed_ms;
} efw_sm_context_t;

/** @brief 状态切换追踪回调；只在成功切换后调用。 */
typedef void (*efw_sm_trace_fn_t)(const efw_sm_context_t *ctx,
                                  const char *from_state,
                                  const char *to_state,
                                  uint32_t time_in_state_ms,
                                  void *user);

/**
 * @brief 初始化实例并进入 initial 状态。
 *
 * 初始化会立即执行 initial->on_enter。若 on_enter 失败，调用前的上下文
 * 会恢复。
 */
efw_status_t efw_sm_init(efw_sm_context_t *ctx, const char *name,
                          const efw_state_def_t *initial,
                           const efw_sm_transition_t *transitions, uint8_t count);

/**
 * @brief 执行当前状态的 on_tick，并择优执行一条满足条件的转移。
 *
 * RESET 返回 EFW_ERR_NOT_READY；SAFE_STOP 拒绝运行期状态修改；FROZEN、
 * RUNNING 和 MAINTENANCE 保留运行接口。
 */
efw_status_t efw_sm_tick(efw_sm_context_t *ctx);

/** @brief 显式执行 exit -> 切换 current -> enter；SAFE_STOP 拒绝切换。 */
efw_status_t efw_sm_transition_to(efw_sm_context_t *ctx, const efw_state_def_t *target);

/** @brief 替换实例使用的转移表；调用方负责保证数组生命周期。 */
efw_status_t efw_sm_set_transitions(efw_sm_context_t *ctx, const efw_sm_transition_t *transitions, uint8_t count);

/** @brief 获取当前状态名称；无效上下文返回空字符串。 */
const char *efw_sm_current_state(const efw_sm_context_t *ctx);

/** @brief 获取当前状态定义指针；无效上下文返回 NULL。 */
const efw_state_def_t *efw_sm_current_def(const efw_sm_context_t *ctx);

/** @brief 返回当前时间基准与进入状态时间的差值。 */
uint32_t efw_sm_time_in_state(const efw_sm_context_t *ctx);

/** @brief 设置应用提供的当前时间，不会触发状态回调。 */
void efw_sm_set_elapsed(efw_sm_context_t *ctx, uint32_t elapsed_ms);

/** @brief 设置或清除状态切换追踪回调。 */
void efw_sm_set_trace_callback(efw_sm_trace_fn_t callback, void *user);

#endif

#endif
