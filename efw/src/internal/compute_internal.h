#ifndef EFW_INTERNAL_COMPUTE_H
#define EFW_INTERNAL_COMPUTE_H

/**
 * @file    compute_internal.h
 * @brief   配置期与内置逻辑使用的 Algorithm 名称操作。
 *
 * 运行期访问使用 public handle API；名称只在注册、绑定校验和注销时使用。
 */

#include "efw/algorithm/registry.h"

/** @brief 按名称获取算法描述。 */
efw_status_t efw_algo_get(const char *name, const efw_algo_ops_t **out_ops);
/** @brief 移除算法，不释放 ctx。 */
efw_status_t efw_algo_unregister(const char *name);
/** @brief 按名称查找并调用算法 run 回调。 */
efw_status_t efw_algo_run(const char *name, const void *in, uint16_t in_size,
                          void *out, uint16_t out_size);

#endif
