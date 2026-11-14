#ifndef EFW_IO_H
#define EFW_IO_H

/**
 * @file io.h
 * @brief IO 层聚合入口：HAL 与 COMM。
 *
 * 这一层只描述"如何和硬件/链路打交道"，不包含设备语义、算法或业务逻辑。
 */

#include "efw/core/config.h"
#include "efw/io_base.h"

#if EFW_ENABLE_HAL
#include "efw/hal/hal.h"
#endif

#if EFW_ENABLE_COMM
#include "efw/comm/comm.h"
#endif

#endif
