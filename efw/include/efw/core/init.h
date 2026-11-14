#ifndef EFW_CORE_INIT_H
#define EFW_CORE_INIT_H

/**
 * @file    init.h
 * @brief   EFW 总初始化入口。
 *
 * 不使用 Application runtime 时，先调用 efw_init() 进入新的 lifecycle epoch，
 * 再调用各层 registry_init()；此后才允许 register / get_handle。
 * 使用 efw_app_prepare() 的应用无需直接调用（prepare 内部会调用它）。
 */

#include "efw/core/common.h"

/** @brief 初始化 EFW 全局注册表和核心服务，进入新 lifecycle epoch。 */
efw_status_t efw_init(void);

#endif
