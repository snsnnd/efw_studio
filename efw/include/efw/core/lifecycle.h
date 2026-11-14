#ifndef EFW_LIFECYCLE_H
#define EFW_LIFECYCLE_H

#include "efw/core/common.h"

/** @brief EFW runtime lifecycle. */
typedef enum {
    /** 尚未 efw_init()：任何注册与运行操作都返回 EFW_ERR_NOT_READY。 */
    EFW_LIFECYCLE_RESET = 0,
    /** 配置期：注册对象、分配 handle、绑定 IO、建立依赖只在此阶段合法。 */
    EFW_LIFECYCLE_CONFIGURING,
    /** 配置已锁定：模块正在按依赖顺序 init/start，业务代码不应停留在此状态。 */
    EFW_LIFECYCLE_FROZEN,
    /** 运行期：read / write / run / step 的唯一正常阶段。 */
    EFW_LIFECYCLE_RUNNING,
    /** 停机过渡态：模块正在逐个 stop，业务操作被拒绝。 */
    EFW_LIFECYCLE_MAINTENANCE,
    /** 安全终态：不可回退，只有停机类操作仍可用；重新运行须 efw_app_prepare()。 */
    EFW_LIFECYCLE_SAFE_STOP
} efw_lifecycle_state_t;

/*
 * =========================================================================
 * 全局状态机（唯一权威，单向推进）
 * =========================================================================
 *
 *   efw_init()        efw_app_start()                  efw_app_stop()
 *      |                    |                                |
 *      v                    v                                v
 *   RESET -> CONFIGURING -> FROZEN -> RUNNING -> MAINTENANCE -> SAFE_STOP
 *             配置期                  运行期                       终态
 *
 * 库内共有三套状态，作用域不同，不存在重复定义：
 *   - 本状态机：全系统唯一，决定“现在能不能配置 / 能不能跑”。
 *   - efw_app_state_t（efw/app/runtime.h）：应用对象自身的阶段，每 epoch 一份。
 *   - efw_module_lifecycle_state_t（efw/module/module.h）：每个模块各自的阶段，N 份。
 * 模块状态由 efw_app_start/stop 按依赖顺序推进；应用对象的操作同时受本状态机门禁约束。
 *
 * =========================================================================
 * 操作 × 状态 允许矩阵
 * =========================================================================
 * 记号：OK=允许，NR=EFW_ERR_NOT_READY，FZ=EFW_ERR_FROZEN，IS=EFW_ERR_INVALID_STATE
 *
 *   操作族                              | RESET | CONFIGURING | FROZEN | RUNNING | MAINTENANCE | SAFE_STOP
 *   ------------------------------------+-------+-------------+--------+---------+-------------+----------
 *   注册/取 handle/绑定/依赖/通道/事件    | NR    | OK          | FZ     | FZ      | FZ          | FZ
 *   sensor read / algo run              | NR    | OK          | OK     | OK      | OK          | IS
 *   hal / comm 读写                     | NR    | OK          | OK     | OK      | OK          | IS
 *   actuator write/set_speed/set_diff   | NR    | OK          | OK     | OK      | OK          | IS
 *   actuator stop/disable               | NR    | OK          | OK     | OK      | OK          | OK
 *   algo reset                          | NR    | OK          | OK     | OK      | OK          | OK
 *   comm close                          | NR    | OK          | OK     | OK      | OK          | OK
 *
 * 停机类操作（stop / disable / reset / close）刻意放行 SAFE_STOP，用于故障后收尾。
 *
 * 应用层 API 的门禁（同时还要满足 efw_app_state_t，见 efw/app/runtime.h）：
 *   efw_app_prepare : RUNNING / MAINTENANCE 返回 EFW_ERR_BUSY；其余状态可调用。
 *                     内部会重新 efw_init()（epoch 自增、旧 handle 全部失效），
 *                     因此这也是从 SAFE_STOP 恢复运行的唯一官方路径。
 *   efw_app_start   : 应用与全局都需处于 CONFIGURING；已 RUNNING 时幂等返回 EFW_OK。
 *   efw_app_step    : 应用与全局都需处于 RUNNING，否则返回 EFW_ERR_INVALID_STATE。
 *   efw_app_stop    : 已 STOPPED 时幂等返回 EFW_OK；成功停机后全局进入 SAFE_STOP。
 *
 * =========================================================================
 * 错误码语义（为什么同一“时机不对”会有四种码）
 * =========================================================================
 *   EFW_ERR_NOT_READY     : 运行时尚未就绪 —— 处于 RESET，或对象/句柄属于旧 epoch。
 *   EFW_ERR_FROZEN        : 该操作要求配置期，但配置期已过（FROZEN 及之后）。
 *   EFW_ERR_INVALID_STATE : 操作本身合法但当前状态禁止（SAFE_STOP 下的业务操作、
 *                           非 RUNNING 下的 step、已 STOPPED 的旧应用对象）。
 *   EFW_ERR_BUSY          : 另一个任务正持有执行权，或已有应用对象占用本 epoch；
 *                           稍后重试或先释放旧对象即可。
 */

/** @brief Reset the lifecycle state before a new efw_init() sequence. */
efw_status_t efw_lifecycle_init(void);

/** @brief Return the current lifecycle state. */
efw_lifecycle_state_t efw_lifecycle_get_state(void);

/**
 * @brief Return the current initialization epoch.
 *
 * The value changes on every lifecycle reset sequence and is never zero after
 * initialization. It wraps from UINT32_MAX to 1. Generated/runtime handle
 * caches can store this value and discard cached numeric handles when it
 * changes.
 */
uint32_t efw_lifecycle_get_epoch(void);

/**
 * @brief Apply one valid lifecycle transition.
 *
 * Valid transitions are RESET -> CONFIGURING -> FROZEN -> RUNNING ->
 * MAINTENANCE -> SAFE_STOP. Other transitions return EFW_ERR_INVALID_STATE.
 *
 * SAFE_STOP 是终态，没有出边；重新运行需要 efw_app_prepare()（内部调用
 * efw_init() 使 epoch 自增），之后所有旧 handle 均失效。
 */
efw_status_t efw_lifecycle_transition(efw_lifecycle_state_t next_state);

/**
 * @brief Require the runtime to be in its mutable configuration state.
 *
 * This is used by central registration and binding configuration paths. RESET
 * returns EFW_ERR_NOT_READY; FROZEN and later return EFW_ERR_FROZEN.
 *
 * 完整的操作 × 状态允许矩阵见文件顶部注释。三处门禁的差异只在于“放行哪些状态”：
 *   - 配置门禁（本函数）：仅 CONFIGURING。
 *   - 业务门禁（read / write / run）：除 RESET 与 SAFE_STOP 外均放行。
 *   - 停机门禁（stop / disable / reset / close）：除 RESET 外均放行。
 */
efw_status_t efw_lifecycle_require_configuring(void);

#endif
