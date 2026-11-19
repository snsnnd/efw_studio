# STM32 工程导入

EFW Studio 可以原地打开由 STM32CubeMX 生成、再用 Keil MDK 编译的工程。

## 使用

1. 在 CubeMX 中完成芯片、外设和时钟配置，并生成 Keil 工程。
2. 欢迎页的项目目录输入工程根目录，也可以直接输入 `.ioc` 或 `MDK-ARM/*.uvprojx` 路径。
3. 点击“导入 STM32…”。工具只在工程根目录新增 `efw.json`，不会复制、移动或改写 CubeMX/Keil 文件。
4. 在蓝图中添加 `sensor.custom`、`processor.custom`、`actuator.custom`，函数选择器只列出 `Core` 和自定义目录中带 `@efw.function` 的 C 实现。
5. 绑定函数后点击“生成 generated/”，v2 工程会生成 `generated/efw_app.c`、`generated/efw_slots.c`、`generated/efw_generated.h`、`generated/efw_slots.h`，以及 `blueprint.ir.json`、`schedule.json`。Host 工程另外生成 `efw_host_main.c` 与 `CMakeLists.txt`；STM32 不覆盖 CubeMX/Keil 工程。

## 工程识别

- `.ioc` 提供芯片型号、CubeMX 版本、项目名和目标工具链。
- `.uvprojx` 提供 Keil 工程名、实际源码文件和头文件搜索路径。
- 资源管理器显示 Keil 工程源码根目录中的 `.c/.h` 文件。
- 函数扫描默认排除 `Drivers`、`Middlewares`、`RTE` 和 `MDK-ARM`，避免 HAL/启动库函数淹没业务函数列表。

## 生成文件的接入

`generated/` 不会覆盖 CubeMX 的 `Core/Src/main.c`。在 Keil 中把 `efw_app.c` 和
`efw_slots.c` 加入工程，把 `generated/` 加入头文件搜索路径，并在 BSP/平台初始化
完成后按生成头文件声明的顺序启动：

```c
#include "efw/efw.h"
#include "efw/platform/platform.h"
#include "efw_generated.h"

/* prepare 内部通过 App Runtime 执行 efw_init + platform_init。 */
if (efw_generated_prepare(efw_platform_stm32_init) != EFW_OK) Error_Handler();
efw_stm32_bsp_init();                 /* 安装 BSP/IRQ 所属权 */
if (efw_generated_configure() != EFW_OK) Error_Handler();
if (efw_generated_start() != EFW_OK) Error_Handler();
efw_stm32_bsp_start();                /* 使能目标外设 */

for (;;) {
    if (efw_generated_step() != EFW_OK) Error_Handler();
}
```

停机时先把生命周期推进到 `MAINTENANCE`，再调用 `efw_generated_shutdown()`；
shutdown 内部按逆序移除 App 持有的任务，并在 `efw_app_stop()` 中进入
`SAFE_STOP`。生成代码只使用公开的 `efw/app/runtime.h` 与
`efw/core/task.h`，不再包含 `internal/scheduler.h`，也不提供
`efw_component_startup()`、`efw_runtime.c` 或
`efw_app_generated_register_scheduler_tasks()`。生成路径要求
`EFW_ENABLE_MODULE=1` 且 `EFW_ENABLE_SCHEDULER=1`。

当前 F103 示例选择 Arm Compiler 6（ARMCLANG），因为 EFW 的 SPSC channel 和
Scheduler 使用 C11 原子语义；旧 ARMCC 5 不提供 `<stdatomic.h>`。

## F103 历史产物的边界

`examples/zhixianxunji/mishiduobao_f103` 已迁移到 v2；uvprojx 编译
`generated/efw_app.c` 和 `efw_slots.c`，主程序使用 generated App Runtime。
迁移前的 `generated/efw_runtime.c/.h` 已删除，仓库不再保留 v1 pump 产物。
