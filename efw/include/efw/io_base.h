#ifndef EFW_IO_BASE_H
#define EFW_IO_BASE_H

/**
 * @file io_base.h
 * @brief IO 层基类：HAL 与 COMM 共用的身份与生命周期入口。
 *
 * 具体 ops 的首成员必须是 efw_io_base_t；read/write/ioctl 与 send/recv
 * 保留各自语义，不合并成统一数据路径。
 */

#include "efw/core/common.h"
#include "efw/core/handle.h"

typedef enum {
    EFW_IO_KIND_HAL = 0,
    EFW_IO_KIND_COMM
} efw_io_kind_t;

typedef struct {
    const char *name;
    efw_io_kind_t kind;
    void *ctx;
} efw_io_base_t;

typedef efw_handle_t efw_io_handle_t;

typedef efw_handle_t efw_hal_handle_t;
typedef efw_handle_t efw_comm_handle_t;

/** @brief 把 HAL handle 解释为层 handle；不做隐式转换。 */
static inline efw_io_handle_t efw_io_handle_from_hal(efw_hal_handle_t handle)
{
    return handle;
}

/** @brief 把 COMM handle 解释为层 handle；不做隐式转换。 */
static inline efw_io_handle_t efw_io_handle_from_comm(efw_comm_handle_t handle)
{
    return handle;
}

static inline efw_hal_handle_t efw_io_handle_to_hal(efw_io_handle_t handle)
{
    return handle;
}

static inline efw_comm_handle_t efw_io_handle_to_comm(efw_io_handle_t handle)
{
    return handle;
}

/** @brief 按 kind 调用 HAL init 或 COMM open。 */
efw_status_t efw_io_open(efw_io_handle_t handle);
/** @brief HAL 无 close 语义时为空操作；COMM 调用 close。 */
efw_status_t efw_io_close(efw_io_handle_t handle);

#endif
