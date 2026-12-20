#include "efw/efw.h"

#include "../internal/scheduler.h"
#include "../internal/app_runtime.h"
#include "../internal/module_registry.h"

/**
 * @brief 初始化核心框架（core 层）。
 *
 * 组件层（IO / Device / Compute）的注册表由各自层负责初始化，core 不引用
 * 任何组件符号。具体对象仍然属于 BSP 或应用，不在此处注册。
 */
efw_status_t efw_init(void) {
    efw_status_t s;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    efw_diag_clear(); // 清理/初始化诊断模块的信息
    efw_platform_reset();

    s = efw_lifecycle_init();
    if (s != EFW_OK) return s;
    s = efw_lifecycle_transition(EFW_LIFECYCLE_CONFIGURING);
    if (s != EFW_OK) return s;

    s = efw_dependency_init();
    if (s != EFW_OK) return s;

#if EFW_ENABLE_MODULE
    s = efw_module_registry_init();
    if (s != EFW_OK) return s;
#endif

#if EFW_ENABLE_EVENT
    s = efw_topic_clear();
    if (s != EFW_OK) return s;
    s = efw_event_queue_init();
    if (s != EFW_OK) return s;
#endif

#if EFW_ENABLE_SCHEDULER
    s = efw_scheduler_init();
    if (s != EFW_OK) return s;
#endif

    return EFW_OK;
}
