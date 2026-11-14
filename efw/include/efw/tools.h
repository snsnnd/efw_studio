#ifndef EFW_TOOLS_H
#define EFW_TOOLS_H

/**
 * @file tools.h
 * @brief 工具层聚合入口：命令控制台与调试输出。
 *
 * 工具层是可选诊断设施，不参与控制回路；关闭宏后不引入任何实现。
 */

#include "efw/core/config.h"

#include "efw/core/command.h"

#if EFW_ENABLE_DEBUG
#include "efw/debug/efw_debug.h"
#if EFW_ENABLE_DEBUG_FAST
#include "efw/debug/efw_debug_fast.h"
#endif
#if EFW_ENABLE_DEBUG_ASYNC
#include "efw/debug/efw_debug_async.h"
#endif
#if EFW_ENABLE_DEBUG_RUNTIME
#include "efw/debug/efw_debug_runtime.h"
#endif
#endif

#if EFW_ENABLE_DEBUG && EFW_ENABLE_LITETUNE
#include "efw/debug/efw_debug_litetune.h"
#endif

#endif
