#ifndef EFW_INTERNAL_REGISTRY_H
#define EFW_INTERNAL_REGISTRY_H

/**
 * @file    registry.h
 * @brief   内部注册表模板：metadata（name/kind）+ typed pool + handle 绑定。
 *
 * 各组件注册表（HAL/COMM/sensor/actuator/algorithm）共享同一套
 * “按名称线性查找 + 容量受限池 + numeric handle”语义。模板不负责
 * 具体类型的校验与依赖图，由调用层在进入模板前后完成。
 */

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "efw/core/common.h"
#include "efw/core/handle.h"

/** @brief 名称必须非空且非 NULL。 */
static inline bool efw_name_valid(const char *name)
{
    return name != 0 && name[0] != '\0';
}

/** @brief 比较两个组件名称；同一字面量指针 O(1) 命中。 */
static inline bool efw_name_eq(const char *a, const char *b)
{
    if (!a || !b) return 0;
    if (a == b) return 1;
    if (a[0] != b[0]) return 0;
    return strcmp(a, b) == 0;
}

/** @brief 注册表 metadata：名称与类型 tag；ops 指针保存在 typed pool 中。 */
typedef struct {
    const char *name;
    uint32_t kind;
} efw_registry_entry_t;

/** @brief 一个组件注册表的全部状态。 */
typedef struct {
    efw_registry_entry_t *entries; /**< metadata 数组，容量与 slot 池一致 */
    const void **pool;             /**< typed pool 的通用视图，保存 ops 指针 */
    size_t capacity;               /**< 当前 pool 容量 */
    size_t count;                  /**< 已注册数量 */
    efw_handle_slot_t *handle_slots;
    size_t handle_capacity;
    efw_handle_registry_t handles;
    _Atomic(uint8_t) *enumerating;
    uint32_t handle_tag;
} efw_registry_t;

void efw_registry_configure(efw_registry_t *registry,
                            efw_registry_entry_t *entries,
                            const void **pool, size_t capacity,
                            efw_handle_slot_t *handle_slots, size_t handle_capacity,
                            _Atomic(uint8_t) *enumerating, uint32_t handle_tag);

/** @brief 清空注册表并开启新的 handle epoch。 */
efw_status_t efw_registry_reset(efw_registry_t *registry);
/** @brief 任务上下文校验；枚举进行中返回 EFW_ERR_BUSY。 */
efw_status_t efw_registry_require_task_context(const efw_registry_t *registry);
/** @brief 注册表尚未 init 时返回 EFW_ERR_NOT_READY。 */
efw_status_t efw_registry_require_current(const efw_registry_t *registry);
/** @brief 同 epoch 内已有对象时返回 EFW_ERR_BUSY。 */
efw_status_t efw_registry_require_resettable(const efw_registry_t *registry);

/** @brief 查重、容量检查、绑定 handle 并写入 pool/metadata。 */
efw_status_t efw_registry_add(efw_registry_t *registry, const char *name,
                              uint32_t kind, const void *ops);
/** @brief 按名称查找 ops。 */
efw_status_t efw_registry_find(const efw_registry_t *registry, const char *name,
                               const void **out_ops);
/** @brief 配置期把名称解析为 numeric handle。 */
efw_status_t efw_registry_get_handle(const efw_registry_t *registry, const char *name,
                                     efw_handle_t *out_handle);
/** @brief 按 numeric handle 解析 ops。 */
efw_status_t efw_registry_get_by_handle(const efw_registry_t *registry, efw_handle_t handle,
                                        const void **out_ops);
/** @brief 解析 ops 并同时返回稳定的 handle 槽位下标（运行期 O(1) 路径）。 */
efw_status_t efw_registry_get_by_handle_ex(const efw_registry_t *registry,
                                           efw_handle_t handle,
                                           const void **out_ops,
                                           size_t *out_index);
/** @brief 解除 handle 绑定并末尾填洞删除。 */
efw_status_t efw_registry_remove(efw_registry_t *registry, const char *name);

size_t efw_registry_count(const efw_registry_t *registry);
size_t efw_registry_count_kind(const efw_registry_t *registry, uint32_t kind);
const void *efw_registry_at(const efw_registry_t *registry, size_t index);

/** @brief 枚举互斥入口；返回 false 表示已有枚举在进行。 */
bool efw_registry_enumerate_begin(const efw_registry_t *registry);
void efw_registry_enumerate_end(efw_registry_t *registry);

#endif
