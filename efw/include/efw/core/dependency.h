#ifndef EFW_DEPENDENCY_H
#define EFW_DEPENDENCY_H

#include "efw/core/common.h"

/** @brief 依赖图中的注册表类别。 */
typedef enum {
    EFW_DEPENDENCY_HAL = 0,
    EFW_DEPENDENCY_COMM,
    EFW_DEPENDENCY_SENSOR,
    EFW_DEPENDENCY_ACTUATOR,
    EFW_DEPENDENCY_MODULE,
    EFW_DEPENDENCY_ALGORITHM,
    EFW_DEPENDENCY_SCHEDULER,
    EFW_DEPENDENCY_STATE_MACHINE,
    EFW_DEPENDENCY_CUSTOM
} efw_dependency_kind_t;

/** @brief 清空当前生命周期的静态依赖边。 */
efw_status_t efw_dependency_init(void);

/**
 * @brief 添加一条 dependent -> dependency 边。
 *
 * 名称由调用方借用，必须在边存在期间保持有效；图不复制或释放名称。
 */
efw_status_t efw_dependency_add(efw_dependency_kind_t dependent_kind,
                                const char *dependent_name,
                                efw_dependency_kind_t dependency_kind,
                                const char *dependency_name);

/** @brief 查询一条精确匹配的依赖边是否存在。 */
bool efw_dependency_has_edge(efw_dependency_kind_t dependent_kind,
                             const char *dependent_name,
                             efw_dependency_kind_t dependency_kind,
                             const char *dependency_name);

/** @brief 删除一条精确匹配的依赖边。 */
efw_status_t efw_dependency_remove(efw_dependency_kind_t dependent_kind,
                                   const char *dependent_name,
                                   efw_dependency_kind_t dependency_kind,
                                   const char *dependency_name);

/** @brief 删除某个 dependent 的全部边，用于注销注册表对象。 */
efw_status_t efw_dependency_remove_for_dependent(efw_dependency_kind_t dependent_kind,
                                                 const char *dependent_name);

/** @brief 查询目标对象是否仍有 incoming dependent 边。 */
bool efw_dependency_has_dependents(efw_dependency_kind_t dependency_kind,
                                   const char *dependency_name);

/** @brief 返回当前依赖边数量。 */
size_t efw_dependency_count(void);

#endif
