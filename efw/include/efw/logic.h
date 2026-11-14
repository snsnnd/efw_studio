#ifndef EFW_LOGIC_H
#define EFW_LOGIC_H

/**
 * @file logic.h
 * @brief 逻辑层聚合入口：状态机等控制流表达。
 *
 * 逻辑对象是值类型，由主动模块在 poll 中驱动，不参与轮询调度。
 */

#include "efw/core/config.h"

#if EFW_ENABLE_STATE_MACHINE
#include "efw/state/state_machine.h"
#endif

#endif
