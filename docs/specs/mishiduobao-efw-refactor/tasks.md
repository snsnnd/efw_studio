# 任务清单：mishiduobao_f103 → 新版 EFW

对应规格：[spec.md](./spec.md)

## T1 改写启动入口
- [x] `Core/Src/main.c`：移除 `efw_app_generated_runtime_t`、`efw_scheduler_handle_t`、`efw_app_generated_*`、`efw_scheduler_tick`、`EFW_ENABLE_SCHEDULER` 条件块。
- [x] 新增 `efw_app_t`、`efw_module_ops_t`（`name="robot"`、`period_ms=1`）、`efw_module_init/poll` 包装函数。
- [x] 启动序列：`efw_app_prepare(&app, efw_platform_stm32_init)` → `efw_stm32_bsp_init()` → `efw_app_add_module(...,&handle)` → `efw_app_start()`。
- [x] 主循环：`efw_app_step(&app)`。

## T2 改写 BSP
- [x] `Core/Src/efw_stm32_bsp.c`：新增 `#include "efw/hal/hal.h"`。
- [x] `efw_hal_ops_t` 改为 `.base/.type/.bus_id/.async` 指定初始化。
- [x] `efw_stm32_bsp_init()` 只做 `efw_hal_registry_init()` + UART init/register。
- [x] 删除 `efw_init`、`efw_platform_stm32_init`、时间提供者、`efw_stm32_bsp_start()` 及其辅助时间函数。
- [x] `Core/Inc/efw_stm32_bsp.h` 同步删除 `efw_stm32_bsp_start` 声明并更新注释。

## T3 更新 Keil 工程
- [x] `MDK-ARM/mishiduobao_f103.uvprojx`：`EFW_ENABLE_MODULE=0` → `=1`。
- [x] IncludePath 追加 `../../../../efw/src`。
- [x] 删除独立 `efw/src/hal/hal_adapter_stm32.c` 文件条目，避免与 `efw_all.c` 重复定义。

## T4 真实构建验证
- [x] 运行 UV4 批量构建，日志写入 `MDK-ARM/refactor-build.log`。
- [x] 确认 0 个 `error:`、无 `Target not created`。
- [x] 确认 `.axf`/`.hex` 产物已更新。

## T5 回归与收尾
- [x] `python -m unittest discover -s tests/studio -t .` 通过。
- [x] 对照 `generated/efw_runtime.c` 复核 1ms/10ms 分频与初始化顺序未变。
- [x] 汇报改动文件与构建日志关键行。
