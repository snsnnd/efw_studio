#ifndef EFW_INTERNAL_INIT_H
#define EFW_INTERNAL_INIT_H

/**
 * @file    init.h
 * @brief   EFW 总初始化入口（内部）。
 *
 * 应用通过 efw_app_prepare() 获得同等初始化；只有内部运行时、工具层
 * 和测试直接调用 efw_init()。
 */

#include "efw/core/common.h"

/** @brief 初始化 EFW 全局注册表和核心服务，进入新 lifecycle epoch。 */
efw_status_t efw_init(void);

#endif
