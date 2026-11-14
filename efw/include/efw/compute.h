#ifndef EFW_COMPUTE_H
#define EFW_COMPUTE_H

/**
 * @file compute.h
 * @brief 计算层聚合入口：算法注册表与内置算法。
 *
 * 计算层是无状态的"输入 -> 输出"变换集合，不拥有硬件，也不主动调度。
 */

#include "efw/core/config.h"
#include "efw/compute_base.h"

#if EFW_ENABLE_ALGORITHM
#include "efw/algorithm/registry.h"
#endif

#if EFW_ENABLE_ALGO_PID || EFW_ENABLE_ALGO_MOVING_AVG || \
    EFW_ENABLE_ALGO_LOW_PASS || EFW_ENABLE_ALGO_RAMP || \
    EFW_ENABLE_ALGO_ENCODER_SPEED || EFW_ENABLE_ALGO_ATTITUDE_COMPLEMENTARY
#include "efw/algorithm/algorithms.h"
#endif

#endif
