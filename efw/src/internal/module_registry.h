#ifndef EFW_MODULE_INTERNAL_H
#define EFW_MODULE_INTERNAL_H

/**
 * @file    module_internal.h
 * @brief   Module 注册表与生命周期控制的内部入口。
 *
 * 这些 API 只服务 App Runtime、工具层和测试；公共头只暴露
 * efw_module_ops_t 与只读状态/统计查询。名称在配置期使用，运行期
 * 控制优先使用 handle。
 */

#include "efw/module/module.h"
#if EFW_ENABLE_SCHEDULER
#include "../internal/scheduler.h"
#endif

/* ====== 注册表 ====== */

/** @brief 使用默认静态池清空模块注册表。 */
efw_status_t efw_module_registry_init(void);
/** @brief 使用调用方提供的指针池清空模块注册表；同 epoch 的非空表返回 EFW_ERR_BUSY。 */
efw_status_t efw_module_registry_init_pool(const efw_module_ops_t **pool, size_t capacity);
/** @brief 注册模块，并按 priority 插入排序表。 */
efw_status_t efw_module_register(const efw_module_ops_t *ops);
/** @brief 按名称查找模块。 */
efw_status_t efw_module_get(const char *name, const efw_module_ops_t **out_ops);
/** @brief 在配置阶段把模块名称解析为 numeric handle。 */
efw_status_t efw_module_get_handle(const char *name, efw_module_handle_t *out_handle);
/** @brief 移除模块指针，不调用 stop 或释放资源；被 Scheduler task 借用时返回 EFW_ERR_BUSY。 */
efw_status_t efw_module_unregister(const char *name);

/** @brief 配置 Module fault owner 到 backend action 的注册表级路由。 */
efw_status_t efw_module_set_fault_policy(const efw_platform_fault_policy_t *policy);

/** @brief 配置 Module -> Module 依赖边；两模块须处于 REGISTERED 阶段。 */
efw_status_t efw_module_add_dependency(const char *dependent_name,
                                       const char *dependency_name);
/** @brief 移除一条 Module -> Module 依赖边。 */
efw_status_t efw_module_remove_dependency(const char *dependent_name,
                                          const char *dependency_name);

#if EFW_ENABLE_SCHEDULER
/** @brief 将 Module 的 poll 回调注册为同名 Scheduler bridge。 */
efw_status_t efw_module_register_scheduler_task(const char *name,
                                                 const efw_module_config_t *schedule,
                                                 efw_scheduler_handle_t *out_handle);
/** @brief 获取由 Module 创建的 Scheduler bridge handle。 */
efw_status_t efw_module_get_scheduler_task_handle(const char *name,
                                                  efw_scheduler_handle_t *out_handle);
/** @brief 仅解除由 Module 创建的 Scheduler bridge，不移除 Module。 */
efw_status_t efw_module_unregister_scheduler_task(const char *name);
#endif

/* ====== 单模块生命周期 ====== */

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
#if EFW_ENABLE_MODULE_MANUAL_POLL
/** @brief 调用指定模块的 poll；仅测试/旧式手工 pump，生产生成路径不编译。 */
efw_status_t efw_module_poll(const char *name);
/** @brief 按 numeric handle 调用模块 poll；仅手工 pump 构建可用。 */
efw_status_t efw_module_poll_handle(efw_module_handle_t handle);
#endif

/* ====== 批量生命周期 ====== */

/** @brief 按拓扑序 init；返回第一个错误，跳过依赖未就绪的下游，继续无关模块。 */
efw_status_t efw_module_init_all(void);
/** @brief 按拓扑序 start；返回第一个错误，跳过依赖未启动的下游，继续无关模块。 */
efw_status_t efw_module_start_all(void);
#if EFW_ENABLE_MODULE_MANUAL_POLL
/** @brief 手工泵全部 poll；仅测试/旧式兼容构建可用。 */
efw_status_t efw_module_poll_all(void);
#endif
/** @brief 按反拓扑序停止全部模块，返回第一个错误但继续遍历。 */
efw_status_t efw_module_stop_all(void);

#endif
