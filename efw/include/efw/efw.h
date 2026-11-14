#ifndef EFW_H
#define EFW_H

/**
 * @file efw.h
 * @brief EFW 核心聚合入口。
 *
 * 只聚合 core：生命周期、模块、调度入口、通信原语与 App 运行时。
 * IO、设备、计算、逻辑与工具层分别由 efw/io.h、efw/devices.h、
 * efw/compute.h、efw/logic.h、efw/tools.h 提供。
 */

#include "efw/core/common.h"
#include "efw/core/config.h"
#include "efw/core/diagnostic.h"
#include "efw/core/dependency.h"
#include "efw/core/handle.h"
#include "efw/core/channel.h"
#include "efw/core/execution_guard.h"
#include "efw/core/mailbox.h"
#include "efw/core/lifecycle.h"
#include "efw/core/registry.h"
#include "efw/core/ds.h"
#include "efw/core/pool.h"
#include "efw/platform/platform.h"
#include "efw/app/runtime.h"
#include "efw/module/module.h"

#if EFW_ENABLE_EVENT
#include "efw/core/event.h"
#endif

/**
 * @brief 初始化 EFW 全局注册表和核心服务。
 *
 * 初始化顺序体现层次依赖：HAL -> COMM -> MODULE/SENSOR/ACTUATOR/ALGORITHM
 * -> STATE MACHINE -> EVENT -> SCHEDULER。函数只清空框架状态，不注册任何
 * 用户对象；用户应在其后按依赖顺序执行注册和绑定。
 */
efw_status_t efw_init(void);

#endif
