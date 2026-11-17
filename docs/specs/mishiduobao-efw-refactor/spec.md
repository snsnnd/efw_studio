# mishiduobao_f103 迁移到新版 EFW（0.12.0）公共 API

## 1. 目标与边界

- 目标工程：`examples/zhixianxunji/mishiduobao_f103`（STM32F103C8 循迹小车）。
- 目标：把工程对 EFW 的调用从旧版 API 改为 `efw/` 当前公共 API，使 Keil AC6 构建 0 error。
- 不改变：`control/`、`motion/`、`sensing/`、`ui/`、`telemetry/` 的业务逻辑；循迹、电机、传感器、OLED、串口行为保持一致。
- 不做：迁移到 `efw.project.json` 组件模型；不提交 git；不改 `efw/` 库源码。

## 2. 现状结论（只读梳理）

旧调用点（仅 3 个文件）：

| 文件 | 旧 API | 新版状态 |
|---|---|---|
| `Core/Src/main.c` | `efw_app_generated_runtime_t`、`efw_app_generated_init`、`efw_app_generated_register_scheduler_task`、`efw_scheduler_tick`、`efw_scheduler_handle_t`、`efw_app_generated_tick` | 公共头文件已无声明（scheduler 仅在 `efw/src/internal/scheduler.h`）。新版入口为 `efw_app_t` + `efw_app_prepare/add_module/start/step` |
| `Core/Src/efw_stm32_bsp.c` | 位置式初始化 `efw_hal_ops_t`（name/type/bus_id/ctx/...）；`efw_init`；`efw_platform_stm32_init`；`efw_app_set_time_provider`；`efw_scheduler_set_time_providers`；`efw_lifecycle_transition` | `efw_hal_ops_t` 首成员改为 `efw_io_base_t base`（name/kind/ctx），并新增 `.async`；注册前需 `efw_hal_registry_init()`；时间提供者由 `efw_app_prepare()` 内部安装；生命周期由 `efw_app_start()` 推进 |
| `Core/Src/efw_stm32_platform.c` | `efw_platform_ops_t` 位置式初始化 | 字段顺序与新头文件一致，无需修改 |

关键新 API 事实（来自 `efw/include/efw/app/runtime.h` 与 `efw/src/app/runtime.c`）：

- `efw_app_prepare(app, platform_init)`：内部 `efw_init()` → 调用 `platform_init()` → 安装 Scheduler 时间源，成功后进入 `CONFIGURING`。
- `efw_app_add_module(app, module, out_handle)`：`out_handle` 不能为 NULL（源码显式校验）；`module->config.period_ms != 0` 时自动注册 Scheduler 任务。
- `efw_app_start(app)`：模块 init → `FROZEN` → 模块 start → `RUNNING`。
- `efw_app_step(app)`：仅在 `RUNNING` 下推进一次 Scheduler。
- 模块 `init/poll` 原型为 `efw_status_t (*)(void *ctx)`。
- `EFW_ENABLE_MODULE` 必须为 1；`EFW_ENABLE_SCHEDULER` 必须为 1。
- `efw_hal_register()` 只能在 `CONFIGURING` 阶段调用；`efw_hal_registry_init()` 必须在注册前调用。

## 3. 目标设计（旧 → 新映射）

| 旧 | 新 |
|---|---|
| `efw_app_generated_runtime_t{init,tick}` | 一个静态 `efw_module_ops_t`：`name="robot"`、`type=EFW_MODULE_APP`、`init=efw_module_init`、`poll=efw_module_poll`、`config.period_ms=1` |
| `efw_app_generated_init()` | `efw_app_start()` → `efw_module_init_all()` 调用 `efw_module_init` → `efw_component_init()` |
| `efw_app_generated_register_scheduler_task(...,1ms)` | `efw_app_add_module()` 自动按 `config.period_ms` 注册 Scheduler |
| `efw_scheduler_tick(0)` / `efw_app_generated_tick()` | `efw_app_step(&app)` → Scheduler → `efw_module_poll` → `efw_component_tick()` |
| `efw_init()` + `efw_platform_stm32_init()` + `efw_stm32_bsp_init()` | `efw_app_prepare(&app, efw_platform_stm32_init)` 后再做 HAL 注册 |
| `efw_stm32_bsp_start()`（FROZEN→RUNNING） | 删除；由 `efw_app_start()` 负责 |
| `efw_scheduler_set_time_providers()` | 删除；`efw_app_prepare()` 内部安装 |
| 位置式 `efw_hal_ops_t` | 指定初始化器：`.base={.name,.kind,.ctx}`、`.type`、`.bus_id`、`.async` |

## 4. 精确改动

### 4.1 `Core/Src/main.c`

1. `USER CODE BEGIN Includes` 改为：
   - `#include "app.h"`
   - `#include "efw_runtime.h"`（保留，声明 `efw_component_init/tick`）
   - `#include "efw/efw.h"`
   - `#include "efw/module/module.h"`
   - `#include "efw_stm32_bsp.h"`
   - 删除 `#include "efw/app/runtime.h"`（已由 `efw/efw.h` 聚合）。
2. `USER CODE BEGIN PV` 替换为：
   - `static efw_app_t efw_app;`
   - `static efw_module_handle_t efw_robot_module_handle;`
   - `static efw_status_t efw_module_init(void *ctx)`：`(void)ctx; efw_component_init(); return EFW_OK;`
   - `static efw_status_t efw_module_poll(void *ctx)`：`(void)ctx; efw_component_tick(); return EFW_OK;`
   - `static const efw_module_ops_t efw_robot_module = { .name="robot", .type=EFW_MODULE_APP, .init=efw_module_init, .poll=efw_module_poll, .config = { .period_ms = EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS } };`
   - 删除 `efw_generated_runtime`、`efw_generated_task_handle`、`EFW_ENABLE_SCHEDULER` 条件块。
3. `main()` 的 `USER CODE BEGIN 2` 改为：
   ```c
   if (efw_app_prepare(&efw_app, efw_platform_stm32_init) != EFW_OK) Error_Handler();
   if (efw_stm32_bsp_init() != EFW_OK) Error_Handler();
   if (efw_app_add_module(&efw_app, &efw_robot_module, &efw_robot_module_handle) != EFW_OK) Error_Handler();
   if (efw_app_start(&efw_app) != EFW_OK) Error_Handler();
   ```
   并新增 `#include "efw_stm32_platform.h"`（`efw_platform_stm32_init` 声明）。
4. 主循环替换为：
   ```c
   while (1) {
     if (efw_app_step(&efw_app) != EFW_OK) { Error_Handler(); }
   }
   ```
   删除 `EFW_ENABLE_SCHEDULER` 条件编译。

### 4.2 `Core/Src/efw_stm32_bsp.c`

1. 头文件：保留 `efw/efw.h`、`efw/hal/hal_adapter.h`，新增 `#include "efw/hal/hal.h"`。
2. `efw_uart3_ops` 改为指定初始化器：
   ```c
   static const efw_hal_ops_t efw_uart3_ops = {
     .base = { .name = "uart3", .kind = EFW_IO_KIND_HAL, .ctx = &efw_uart3 },
     .type = EFW_HAL_UART,
     .bus_id = 3U,
     .async = &efw_uart3_async_ops,
   };
   ```
3. `efw_stm32_bsp_init()` 改为：
   - `efw_hal_registry_init()`
   - `efw_hal_uart_init(&efw_uart3, "uart3", huart3.Init.BaudRate)` + 绑定 `huart`
   - `efw_hal_register(&efw_uart3_ops)`
   - 删除 `efw_init()`、`efw_platform_stm32_init()`、`efw_app_set_time_provider()`、`efw_scheduler_set_time_providers()` 及 `efw_stm32_runtime_time_ms` / `efw_stm32_scheduler_time_us`。
4. 删除 `efw_stm32_bsp_start()`。
5. 保留 DMA pending/complete/error 五个函数与 `efw_platform_critical_enter/exit` 用法不变。

### 4.3 `Core/Inc/efw_stm32_bsp.h`

- 删除 `efw_stm32_bsp_start()` 声明。
- 更新注释：`efw_stm32_bsp_init()` 必须在 `efw_app_prepare()` 之后、`efw_app_start()` 之前调用。

### 4.4 `MDK-ARM/mishiduobao_f103.uvprojx`

1. `<Define>`（约 341 行）把 `EFW_ENABLE_MODULE=0` 改为 `EFW_ENABLE_MODULE=1`；保留 `EFW_ENABLE_SCHEDULER=1`、`USE_STM32_HAL`、`STM32F103xB`、其余 `=0`。
2. `<IncludePath>`（约 343 行）追加 `../../../../efw/src`（`efw_all.c` 内部包含 `internal/*.h`）。
3. 从文件列表中删除独立的 `../.../efw/src/hal/hal_adapter_stm32.c` 条目（`efw_all.c` 在 `EFW_ENABLE_HAL_STM32=1` 时已 `#include` 该文件，保留会重复定义）。
4. 不改动分组结构、启动文件、HAL 源文件与调试配置。

### 4.5 `generated/efw_runtime.{c,h}`

- 保持不变（纯 C，不依赖旧 EFW API）。`efw_component_tick()` 内部仍用 `HAL_GetTick()` 做 10ms/1ms 分频，行为与旧版一致。

## 5. 验证

1. Keil 构建（真实工具链）：
   ```powershell
   $log = 'd:\efw_studio\examples\zhixianxunji\mishiduobao_f103\MDK-ARM\refactor-build.log'
   $p = Start-Process 'D:\STM32\Keil\UV4\UV4.exe' -ArgumentList @('-b','d:\efw_studio\examples\zhixianxunji\mishiduobao_f103\MDK-ARM\mishiduobao_f103.uvprojx','-j0','-o',$log) -PassThru
   Wait-Process -Id $p.Id -Timeout 500
   ```
   验收：日志无 `error:`、无 `Target not created`；`MDK-ARM/mishiduobao_f103/mishiduobao_f103.axf` 与 `.hex` 时间戳更新。
2. 回归：`python -m unittest discover -s tests/studio -t .` 全部通过（确认未破坏 Studio 侧）。
3. 行为对照检查（人工）：
   - 模块周期 1ms = 旧 `EFW_GENERATED_RUNTIME_PUMP_PERIOD_MS`。
   - `efw_component_init` 的调用顺序与旧 `efw_app_generated_init` 相同。
   - `efw_component_tick` 的 10ms 采集/控制/电机、1ms UI/遥测分频不变。
   - UART3 DMA 回调路径（`telemetry.c` 中的 pending/complete/error）不变。

## 6. 风险与回退

- 若 `efw_app_add_module` 返回 `EFW_ERR_FULL`：检查 `EFW_MAX_MODULES`（默认 32，本工程 1 个模块，不会触发）。
- 若链接出现 `efw_scheduler_*` 未定义：确认 `EFW_ENABLE_MODULE=1 && EFW_ENABLE_SCHEDULER=1`。
- 若链接出现 `efw_hal_*` 重复定义：确认已删除 uvprojx 中独立的 `hal_adapter_stm32.c` 条目。
- 任一步失败先保留构建日志，按首个 `error:` 定位；不修改业务层代码规避。
