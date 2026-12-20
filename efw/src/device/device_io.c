/**
 * @file    device_io.c
 * @brief   Sensor/Actuator 多 IO 绑定校验与依赖建模
 *
 * 一个设备可绑定一个主 IO（base.io）和若干附加 IO（base.extra_io）。
 * 注册阶段按 tag 区分 HAL/COMM，并为每个 IO 建立依赖边；
 * 任一 IO 失败时只回滚本次调用新建的依赖边，不触碰调用方已有的边。
 */

#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/handle.h"
#include "efw/comm/comm.h"
#include "efw/device_base.h"
#include "efw/hal/hal.h"
#include "../internal/device_internal.h"

#if EFW_ENABLE_SENSOR || EFW_ENABLE_ACTUATOR

static uint8_t device_io_count(const efw_device_base_t *base)
{
    uint8_t count = base->io != 0u ? 1u : 0u;
    return (uint8_t)(count + base->extra_io_count);
}

static efw_io_handle_t device_io_at(const efw_device_base_t *base, uint8_t index)
{
    if (base->io != 0u) {
        if (index == 0u) return base->io;
        --index;
    }
    return base->extra_io[index];
}

/* 把单个 IO handle 解析成依赖边所需的 (kind, name)。 */
static efw_status_t device_io_target(efw_io_handle_t io,
                                     efw_dependency_kind_t *out_kind,
                                     const char **out_name)
{
    uint8_t tag = (uint8_t)(io >> EFW_HANDLE_TAG_SHIFT);

    if (tag == EFW_HANDLE_TAG_HAL) {
#if EFW_ENABLE_HAL
        const efw_hal_ops_t *hal;
        efw_status_t status = efw_hal_get_by_handle(efw_io_handle_to_hal(io), &hal);
        if (status != EFW_OK) return status;
        *out_kind = EFW_DEPENDENCY_HAL;
        *out_name = hal->base.name;
        return EFW_OK;
#else
        return EFW_ERR_INVALID;
#endif
    }
    if (tag == EFW_HANDLE_TAG_COMM) {
#if EFW_ENABLE_COMM
        const efw_comm_ops_t *comm;
        efw_status_t status = efw_comm_get_by_handle(efw_io_handle_to_comm(io), &comm);
        if (status != EFW_OK) return status;
        *out_kind = EFW_DEPENDENCY_COMM;
        *out_name = comm->base.name;
        return EFW_OK;
#else
        return EFW_ERR_INVALID;
#endif
    }
    return EFW_ERR_INVALID;
}

efw_status_t efw_device_io_validate(const efw_device_base_t *base)
{
    uint8_t total;

    if (!base) return EFW_ERR_INVALID;
    if (base->extra_io_count > EFW_MAX_DEVICE_EXTRA_IO) return EFW_ERR_RANGE;
    total = device_io_count(base);
    for (uint8_t i = 0u; i < total; ++i) {
        efw_io_handle_t io = device_io_at(base, i);
        uint8_t tag;
        if (io == 0u) return EFW_ERR_INVALID;
        tag = (uint8_t)(io >> EFW_HANDLE_TAG_SHIFT);
        if (tag != EFW_HANDLE_TAG_HAL && tag != EFW_HANDLE_TAG_COMM) {
            return EFW_ERR_INVALID;
        }
    }
    return EFW_OK;
}

efw_status_t efw_device_io_link_dependencies(const efw_device_base_t *base,
                                             efw_dependency_kind_t dependent_kind)
{
    bool created[EFW_MAX_DEVICE_EXTRA_IO + 1u] = {false};
    efw_dependency_kind_t kinds[EFW_MAX_DEVICE_EXTRA_IO + 1u];
    const char *names[EFW_MAX_DEVICE_EXTRA_IO + 1u];
    uint8_t total;

    if (!base) return EFW_ERR_INVALID;
    if (base->extra_io_count > EFW_MAX_DEVICE_EXTRA_IO) return EFW_ERR_RANGE;
    total = device_io_count(base);
    if (total > EFW_MAX_DEVICE_EXTRA_IO + 1u) return EFW_ERR_RANGE;
    for (uint8_t i = 0u; i < total; ++i) {
        bool edge_created = false;
        efw_status_t status = device_io_target(device_io_at(base, i),
                                               &kinds[i], &names[i]);
        if (status == EFW_OK) {
            status = efw_dependency_add(dependent_kind, base->name,
                                        kinds[i], names[i]);
            if (status == EFW_OK) {
                edge_created = true;
            } else if (status == EFW_ERR_ALREADY_EXISTS) {
                /* 调用方可能已预先声明同一条边；幂等视为成功，且回滚时
                 * 不能删除不属于本次调用创建的边。 */
                status = EFW_OK;
            }
        }
        if (status != EFW_OK) {
            for (uint8_t j = 0u; j < i; ++j) {
                if (created[j]) {
                    (void)efw_dependency_remove(dependent_kind, base->name,
                                                kinds[j], names[j]);
                }
            }
            return status;
        }
        created[i] = edge_created;
    }
    return EFW_OK;
}

#endif /* EFW_ENABLE_SENSOR || EFW_ENABLE_ACTUATOR */
