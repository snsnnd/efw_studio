#ifndef EFW_INTERNAL_IO_H
#define EFW_INTERNAL_IO_H

/**
 * @file    io_internal.h
 * @brief   配置期 IO 注册表名称操作（HAL/COMM）。
 *
 * 运行期访问使用 public handle API；名称只在注册、绑定校验和注销时使用。
 */

#include "efw/comm/comm.h"
#include "efw/hal/hal.h"

/** @brief 按名称获取 HAL 描述。 */
efw_status_t efw_hal_get(const char *name, const efw_hal_ops_t **out_ops);
/** @brief 从注册表移除 HAL，不调用释放回调。 */
efw_status_t efw_hal_unregister(const char *name);

/** @brief 按名称获取 COMM 描述。 */
efw_status_t efw_comm_get(const char *name, const efw_comm_ops_t **out_ops);
/** @brief 从注册表移除 COMM，不调用释放回调。 */
efw_status_t efw_comm_unregister(const char *name);

#endif
