# 03 目标平台

[返回文档库](../README.md) · [上一章：核心运行时](02-runtime.md) · [下一章：组件与编译链](04-components-and-compiler.md)

## 1. Platform 不只是 `#ifdef STM32`

目标平台系统连接两侧：开发机知道“用哪些工具、哪些资源、怎样产生/检查制品”；固件知道“时钟、HAL、板级初始化和故障动作如何落地”。

| 概念 | 回答的问题 | 示例 |
| --- | --- | --- |
| `platform.kind` | 属于哪类执行环境？ | `host`、`stm32` |
| `platform.profile` / TargetProfile | 哪个已注册目标能力集合？ | `host_default`、`stm32_default`、`stm32g431rbtx` |
| `build.backend` | 由哪种构建路径实现？ | `host_cmake`、`keil`、`g431_gnu_make` |
| TargetBackend | 这个目标与后端整套能力如何组合？ | profile + toolchain/build/resource/flash/debug Providers |
| ToolchainProvider | 本机有什么工具，是否可用？ | 本机 C 编译器、Keil AC6、ARM GNU |
| ResourceProvider | 用户工程声明了哪些硬件事实？ | 从 `.ioc` 提取 GPIO 标签等 |
| BuildProvider | 配置/构建命令是什么，产物有哪些？ | Host CMake、现有 G431 Make 工程 |
| Flash/DebugProvider | 怎样探测、计划或执行硬件相关操作？ | pyOCD load、ARM GDB 计划 |
| 板端 port / HAL adapter | 运行时怎样访问硬件？ | 时钟、临界区、UART、GPIO、用户驱动 |

调用方应解析一次完整 Backend，再使用它的 Provider，不要在 CLI、Service、UI 各自按 `kind` 或 provider 名猜实现。

## 2. 当前三个目标组合

| 组合 | 检查/生成/体检 | Studio 构建/运行 | 硬件与主要限制 |
| --- | --- | --- | --- |
| `host_default` + `host_cmake` | 已接入 | CMake 构建、Host run | 无真实板卡；debug 未形成完整会话 |
| `stm32_default` + `keil` | 导入、索引、检查/生成、Keil 体检路径 | 最终构建由外部 Keil 工程完成 | 通用 flash/debug 为 deferred，不是全型号通用硬件闭环 |
| `stm32g431rbtx` + `g431_gnu_make` | 平台/资源/工具及来源审计；蓝图仍受组件 Provider 限制 | 可编排现有 Make 工程构建；无 Host 式 run | pyOCD flash 有授权与 manifest gate；debug 仅命令计划，不是集成调试会话 |

这张表是实现路径说明，不代表本机已安装对应工具，也不代表本轮已实测板卡。状态应结合 `target capabilities`、`target inspect` 与 doctor 读取。

默认目标均未声明完整 native GPIO 输入能力，`hal.gpio_in` 的存在不等于可在任一平台生成可运行驱动。资源名字被识别，也不等于对应 runtime adapter/生成接入已经完成。

## 3. 两种完全不同的 STM32 工作流

### 3.1 将蓝图接入 CubeMX/Keil 工程

导入工程目录、`.ioc` 或 `.uvprojx` 后新增 `efw.json`，记录源码/include/扫描根和工具链元数据。Studio 不复制整份工程，也不替 CubeMX 重写初始化文件。

推荐步骤：

```bash
uv run efw project import /absolute/path/to/stm32_project
uv run efw info /absolute/path/to/stm32_project --json
uv run efw target capabilities /absolute/path/to/stm32_project --json
uv run efw doctor /absolute/path/to/stm32_project --json
```

然后在蓝图和用户 C 中定义应用，检查并生成，按对应工程规则接入 EFW 与 `generated/`，在 Keil 中完成最终构建。原来的 `main.c`、启动、链接脚本、HAL 初始化仍由用户/外部工程拥有。

导入不是无副作用操作：它新增模型，已有 `efw.json` 会冲突；应先在工程副本中体验，不重复在同一工程运行。

可对照已有的 `examples/f103_line_follower/line_follower_f103/`：它从 CubeMX 初始化进入 `efw_generated_prepare/configure/start`，主循环调用生成 step，是蓝图生成代码接入真实工程的参考，而不是 G431 standalone 那条手写执行路径。该例部分设备操作直接使用用户函数与 STM32 HAL，不能据此认为通用 EFW HAL 组件都已接入；本轮未重建其 Keil 工程或验证实车。

### 3.2 编排已经存在的 G431 standalone 工程

`examples/stm32_g431_cmd_demo` 有自己的 Core/Drivers、Makefile、链接脚本和业务入口。导入后声明专用 profile/backend 及 `external_project=true`。

- Studio 使用 Provider 编排现有 Make build，不改写 CubeMX、Makefile 或固件入口。
- 该路径不要求 `generated/`、`efw.lock`；这是**外部构建边界**，不是蓝图生成已完成。
- Provider 不会选择 Makefile 中具有破坏性的 `flash` 目标。
- 构建与制品来源使用单独证据，而不是拿蓝图生成锁代替 release gate。

因此不能把“G431 build 成功”推广为“通用 STM32 生成链已全通”或“画布修改一定进入了现有 standalone 固件”。

## 4. 先发现能力，再操作

```bash
uv run efw target list --json
uv run efw target show stm32g431rbtx --json
uv run efw target capabilities examples/stm32_g431_cmd_demo --json
uv run efw target inspect examples/stm32_g431_cmd_demo --json
uv run efw doctor examples/stm32_g431_cmd_demo --json
```

工程必须已经存在有效 `efw.json`；未导入时先决定是否在副本导入。inspect/doctor 可能发现缺工具、缺制品、资源解析失败或设备阻塞；这些是有意义的结果，不应为了得到“绿色”而伪造可用状态。

三层状态要分开：

1. **声明/实现支持**：Backend 是否有该操作和 Provider。
2. **本机就绪**：工具、路径、资源、制品、探针是否满足前置条件。
3. **执行与验证结果**：命令是否完成、产物是否可信、硬件是否有观测证据。

## 5. 构建制品与 provenance

`BuildPlan` 使用 tokenized 命令参数与 `ArtifactRef`，后者声明 kind、format、role 和路径。run/flash/debug 应消费声明的制品，不自己猜一组平台特定文件名。

G431 provenance 记录源码指纹、制品大小/SHA-256、protected `release.sha256` 比较和 `verified/candidate` 状态：

- `candidate`：新构建可能正确，但不满足受保护 release 身份匹配。
- `verified`：满足当前 manifest 比较规则；仍只是软件制品身份，不是最新 HIL 通过。
- `release_eligible`：不能仅由构建进程退出码 0 得出。

这里的 verified 不是签名认证，也不等于“当前源码与板上运行字节全部一致”。要以具体报告字段和硬件 readback 为准。

本轮不改写 protected manifest。绝不能在 build/audit 后自动重算 `release.sha256`，把待验证镜像悄悄变成受保护 release。

## 6. 烧录与调试边界

只查看计划：

```bash
uv run efw target flash-plan examples/stm32_g431_cmd_demo --json
uv run efw target debug-plan examples/stm32_g431_cmd_demo --json
```

- plan 不自动构建，也不等于已连接调试器或已烧录。
- G431 release gate 在 pyOCD 探针检查前执行；缺失、损坏或不匹配 manifest 可直接 blocked。
- 实际 `target flash` 必须提供 `--allow-destructive` 和非空 `--reason`。
- 放行 candidate 还需要独立 `--allow-unmanifested` 与原因；不会改写 protected manifest。
- 当前没有独立 `target reset` 或完整 `target debug` 会话命令；需要外部工具的后续操作不能写成现有 CLI 功能。

本知识库不提供默认直接执行的刷机流水线。确认设备、制品、备份、授权和验证方法后才执行有破坏性的硬件动作；不要因为“想看看能不能跑”就顺带烧录。

## 7. 资源与板级责任

`.ioc` 是外部资源事实来源之一，GPIO 标签等可用于稳定引用。组件资源契约、目标 capability、resource manifest 三者都匹配才有机会进入后续生成；Studio 不擅自更改 pinmux 或 CubeMX 输出。

板级代码仍负责：

- 时钟与 HAL 初始化、外设句柄和引脚模式。
- 中断与主循环的分工、单调时钟和短临界区。
- 设备特定超时、异步状态机与安全停机动作。
- 将生成/手写 App 接入唯一执行循环。

例如同步 I2C 读取或大块显示刷新可能阻塞协作式 Scheduler。增加 RTOS 不能自动修复驱动阻塞和时序契约。

## 8. RAM、容量与 HIL

G431 有目标容量 profile 与 `tools/audit_g431_ram.py`。工具比较普通、watchdog、LCD、LiteTune 等软件变体，并在隔离输出目录中审计容量变化。

不要混用以下指标：

1. GNU `size` 经典 `data+bss` gate。
2. ELF section 的 `.data/.bss/.noinit` 静态占用。
3. linker `_end` 到 `_estack` 的物理间隙。
4. 真实运行中的最大栈深、水位、ISR 嵌套和任务耗时。

前 3 项是构建/链接事实，第 4 项需要运行测量。Host 的 `EFW_ERR_FULL` 边界测试只能证明静态池拒绝越界注册，不能证明目标板不会栈溢出。

HIL 至少应绑定目标、工具版本、镜像 SHA-256、烧录/回读和 UART/外设观测。`docs/HIL_RESULTS_WINDOWS.md` 是历史证据，不应在没有新运行记录时说当前工作区已经通过。

## 代码与测试入口

- `efw_studio/platform/targets.py:61`：三个目标声明。
- `efw_studio/platform/backend.py:31`、`:135`、`:211`：组合、解析和注册。
- `efw_studio/platform/providers.py:51`、`:85`：制品与命令计划。
- `efw_studio/platform/g431.py:53`、`:119`：external build 与 provenance。
- `efw_studio/platform/hardware.py:15`、`:82`、`:165`：授权、flash、GDB 计划。
- 回归：`tests/studio/test_backend.py`、`test_platform.py`、`test_target_operations.py`、`test_g431_provenance.py`、`efw/tests/efw_g431_config_profile_test.c`。
