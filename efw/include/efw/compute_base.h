#ifndef EFW_COMPUTE_BASE_H
#define EFW_COMPUTE_BASE_H

/**
 * @file compute_base.h
 * @brief Compute 层基类：算法等计算节点的统一身份与执行入口。
 */

#include "efw/core/common.h"
#include "efw/core/handle.h"
#include "efw/io_base.h"

typedef enum {
    EFW_COMPUTE_KIND_ALGORITHM = 0
} efw_compute_kind_t;

typedef struct {
    const char *name;
    efw_compute_kind_t kind;
    void *ctx;
    efw_status_t (*reset)(void *ctx);
    efw_status_t (*run)(void *ctx, const void *in, uint16_t in_size,
                        void *out, uint16_t out_size);
} efw_compute_base_t;

typedef efw_handle_t efw_compute_handle_t;

typedef efw_handle_t efw_algo_handle_t;

static inline efw_compute_handle_t efw_compute_handle_from_algo(efw_algo_handle_t handle)
{
    return handle;
}

static inline efw_algo_handle_t efw_compute_handle_to_algo(efw_compute_handle_t handle)
{
    return handle;
}

#endif
