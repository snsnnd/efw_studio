/*
 * efw_app_entry 引导入口（用户文件）。
 *
 * 该文件由 efw-studio 首次创建，之后归用户所有；
 * 生成器只会更新 generated/ 与 USER CODE 区。
 *
 * 来源哈希：linecar0
 * EFW 版本：0.12.0
 * 生成：efw-studio 0.1.0
 */

#include "efw_app_entry.h"

/* USER CODE BEGIN EFW_INCLUDES */
/* USER CODE END EFW_INCLUDES */

int main(void)
{
    /* USER CODE BEGIN EFW_SETUP */
    /* USER CODE END EFW_SETUP */

    if (efw_app_boot() != EFW_OK) {
        return 1;
    }
    for (;;) {
        efw_app_tick();
    }
}
