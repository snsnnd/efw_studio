#ifndef EFW_TEST_INIT_H
#define EFW_TEST_INIT_H

#include "efw/efw.h"
#include "efw/io.h"
#include "efw/devices.h"
#include "efw/compute.h"
#include "internal/app_runtime.h"

/* 测试用全栈初始化：core + IO + Device + Compute。
 * 生产环境下各层由使用者自行配置；core 的 efw_init 只初始化 core。 */
static inline efw_status_t efw_test_init(void)
{
    efw_status_t s = efw_init();
    if (s != EFW_OK) return s;
#if EFW_ENABLE_HAL
    s = efw_hal_registry_init();
    if (s != EFW_OK) return s;
#endif
#if EFW_ENABLE_COMM
    s = efw_comm_registry_init();
    if (s != EFW_OK) return s;
#endif
#if EFW_ENABLE_SENSOR
    s = efw_sensor_registry_init();
    if (s != EFW_OK) return s;
#endif
#if EFW_ENABLE_ACTUATOR
    s = efw_actuator_registry_init();
    if (s != EFW_OK) return s;
#endif
#if EFW_ENABLE_ALGORITHM
    s = efw_algo_registry_init();
    if (s != EFW_OK) return s;
#endif
    return EFW_OK;
}

#endif
