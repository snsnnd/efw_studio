# 02 核心运行时

[返回文档库](../README.md) · [上一章：系统模型](01-system-model.md) · [下一章：目标平台](03-target-platform.md)

## 1. “核心”有广义和狭义

广义的 `efw/` 是可嵌入应用的 C11 库体系；狭义 `efw_core` 只负责执行基础设施。不能因为都在 `efw/` 中就让核心头文件重新包含所有驱动、算法和调试功能。

| 链接目标 | 公开入口 | 职责 |
| --- | --- | --- |
| `efw_core` | `efw/efw.h`、`efw/app/runtime.h`、`efw/core/*` | 初始化、生命周期、依赖、Module、Scheduler、App、基础通信原语 |
| `efw_io` | `efw/io.h` | IO/HAL 注册、异步 HAL、STM32 适配、COMM |
| `efw_devices` | `efw/devices.h` | Sensor/Actuator 注册与具体设备实现，依赖 core/io |
| `efw_compute` | `efw/compute.h` | 算法注册及 PID、滤波、估计等实现 |
| `efw_logic` | `efw/logic.h` | 状态机等逻辑辅助 |
| `efw_tools` | `efw/tools.h` | 命令台、调试/LiteTune 等工具能力 |
| `efw_platform_host` | `efw/platform/host.h` | Host 时钟与模拟执行上下文 |
| `efw_components` | CMake INTERFACE 目标 | IO + devices + compute 聚合，不是蓝图 JSON 注册表 |
| `efw` | CMake INTERFACE 目标 | 已启用链接层的聚合，方便仓库测试和示例 |

CMake 的库层开关决定构建哪些库；`EFW_ENABLE_*` 宏决定库中哪些功能编译；`EFW_MAX_*` 决定静态池容量。三者相互相关，但不是同一个开关。

## 2. 五个运行时实体

### App：唯一执行所有者

`efw_app_t` 负责一次应用的组装与运行。它必须零初始化、地址稳定，不能在运行中复制。一个 epoch 只允许一个活动 App。

最重要的不变量是：**同一条业务执行链只由一个所有者驱动。** 使用 App 后，不应再为同一批 Module/Task 手动调用 Scheduler tick、Module poll 或绕过 App 增加注册。

### Module：业务生命周期单元

`efw_module_ops_t` 描述名称、类型、上下文、初始化/启动/轮询/停止回调及配置。Module 可以承担采样、控制或后台服务；它不是 RTOS 线程。

模块依赖用于初始化、同周期执行与停止顺序，而不应该依靠注册数组位置暗示顺序。`period_ms=0` 的模块可以只参与生命周期，不自动形成周期调度。

### Task：执行策略与回调描述

`efw_task_descriptor_t` 包含 `name`、`fn`、`ctx` 和唯一 `efw_task_config_t`：周期、deadline、budget、criticality、overrun 与 callback failure 策略。

Module 可以通过 App 接到 Scheduler；生成器也可经 `efw_app_add_task` 注册 canonical task。不要在 Module、Scheduler 和生成器里各维护一套不同含义的周期策略。

### Handle/Registry：受约束的对象访问

注册表管理固定容量的对象身份与状态。名称便于配置/查找，handle 用于受检查访问。借用的名称、ops、context 和缓冲区必须保持有效；不要把栈上临时对象注册后立刻返回，也不要跨重新初始化继续使用旧 handle。

### Platform Backend：执行环境能力

C 平台后端提供时钟、执行上下文、临界区以及可选故障动作等 hook。它与 Python 侧 Target Backend 相互配合，但不是同一个对象：前者在程序运行时工作，后者在开发机选择工具/资源/命令。

## 3. 正确的生命周期顺序

推荐手写应用先读 `efw/examples/functional_app.c`，按以下顺序组织：

1. 零初始化 App 和生命周期足够长的上下文。
2. `efw_app_prepare(&app, platform_init)`：重置 core 并安装平台。
3. 按需初始化 IO/设备/算法等注册表，注册实际对象并绑定数据连接。
4. `efw_app_add_module` / `efw_app_add_task`，补充依赖。
5. `efw_app_start`：初始化、冻结配置、启动并进入运行态。
6. 主循环反复 `efw_app_step`：按平台时钟推进一次非等待调度。
7. `efw_app_stop`：逆依赖停止；成功后幂等，停止失败按 API 允许重试。

先注册再 prepare 是错误顺序，因为 prepare 会重置 core 注册状态。stop 后不能不经 prepare 就直接 start 重启。

`efw_app_step` 不等于睡眠一个 tick。板端时钟独立前进；Host 测试可以用 `efw_platform_host_set_time` 显式推进，以确定性验证周期和依赖，而不是验证操作系统定时精度。

生成应用则通过 `efw_generated_prepare → configure → start → step` 包装同一 App API。蓝图结构 Module 不一定对应一个 C Module 注册实例，周期逻辑也可以注册为 canonical task。停止时遵守生成接口的静默边界；例如默认 Host main 先进入 `MAINTENANCE`，再调用 `efw_generated_shutdown`，不能照搬手写 App stop 的任意调用时机。

## 4. 调度、实时性与故障

当前 Scheduler 是协作式执行：一个同步 callback 阻塞时，后面的工作必须等待。设置 budget/deadline 能提供测量和策略，不会把阻塞函数变成可抢占线程。

- `period_ms`：期望释放间隔。
- `budget_us`：一次回调的执行预算。
- `deadline_ms`：期限策略，不等于周期别名。
- criticality：关键性及故障升级规则。
- overrun policy：记录、跳过下次或让 tick 失败等有界处理。
- callback failure policy：回调错误时失败、暂停或记录等处理。

普通返回错误、调度错误、App 故障观察者、平台 reset/watchdog 等动作是不同层次。App 的 fault policy 不把参数错误、容量不足等调用方错误随意升级成整机重启；具体 Runtime 故障才能按配置路由到平台动作。

Host 仿真和软件测试不能替代 MCU 上的时钟精度、ISR 延迟、栈高水位和阻塞上界测量。

## 5. 数据与事件的三种常见方式

| 机制 | 语义 | 使用场景/约束 |
| --- | --- | --- |
| 同步 topic 回调 | publish 在当前上下文直接调用订阅者 | 简单同步广播；慢回调会阻塞发布者，不会自动创建线程 |
| 事件队列 / channel | 有界存储和受约束的生产/消费 | ISR 与任务解耦时使用明确 ISR API 和平台临界区，不任意跨上下文调用 |
| mailbox | 保留最新快照 | 不同周期模块消费最新数据，不保证每一次历史更新均被消费 |

蓝图生成的 topic 还可能采用 mailbox/序号并由 subscriber 的周期 poll 消费，不能把它直接等同于 `efw_topic_publish` 的同步调用栈。

IO、Sensor、Actuator 与算法则负责各自契约。比如 PID 是核心算法实现，不应在 Studio 中复制一套数学内核；但特定板上的采样函数、PWM 输出和异步传输状态机仍可能需要板级/用户代码。

## 6. 构建并运行第一个手写示例

前提：仓库根目录、CMake ≥ 3.16、C11 编译器和对应构建工具。以下会在新目录生成本地构建输出，不涉及硬件：

```bash
cmake -S efw -B .audit/handbook-runtime -DEFW_BUILD_TESTS=ON -DEFW_BUILD_EXAMPLES=ON
cmake --build .audit/handbook-runtime --config Release
ctest --test-dir .audit/handbook-runtime -C Release --output-on-failure -R efw_functional_app
```

示例通过受控 Host 时间验证 10 ms 采样、20 ms 控制、mailbox 与依赖顺序。它比从一份庞大 STM32 工程开始更适合理解执行底座。

生产/裁剪构建应关闭 `EFW_BUILD_TESTS`；测试或 benchmark 构建会启用手工 Module pump 相关路径，不能把这种测试专用模式当作生产接入范式。完整测试配置要求所有相关层与功能开启，裁剪后链接不了完整测试不是测试工具故障。

## 7. 板级接入与容量

使用 `EFW_USER_CONFIG` 或工程配置头覆盖功能/容量，保持库和使用者编译宏一致。不要为了缩小某块板的 RAM，直接修改所有平台的通用默认值。

G431 有单独容量 profile 和审计工具；静态池填满应返回 `EFW_ERR_FULL`，不应越界。链接后的 `.data/.bss/.noinit`、工具 size gate、物理 RAM 间隙和运行时栈高水位是不同指标，见目标平台章节。

当前配置对 ARMv6-M（如 Cortex-M0/M0+）有显式拒绝；不要把“支持 STM32”理解为所有 STM32 内核/工具链无需适配均能链接。

## 8. 不属于 Runtime 的责任

- 不解析蓝图 JSON，不负责可视化坐标。
- 不管理 Python 项目 revision、保存事务或生成预览 token。
- 不安装本机 ARM 工具链，不选择某个 pyOCD 探针。
- 不替用户实现所有板级初始化、传感器时序和安全控制策略。
- 调试/LiteTune 能力不等于 Studio 已有完整图形单步调试器。

## 代码与测试入口

- `efw/include/efw/efw.h:8`：狭义 core 聚合边界。
- `efw/CMakeLists.txt:71`、`:197`、`:211`：库分层与测试条件。
- `efw/include/efw/app/runtime.h:72`、`:101`：App 所有权和公开 API。
- `efw/include/efw/core/task.h:27`：统一任务策略/descriptor。
- `efw/include/efw/core/scheduler.h:23`：可观测调度统计。
- `efw/include/efw/core/event.h:22`：同步 topic 上下文。
- `efw/examples/functional_app.c:75`：完整组装与运行范例。
- 回归：`efw/tests/efw_functional_app_test.c`、`efw_execution_owner_test.c`、`efw_scheduler_capacity_test.c`、`efw_dependency_test.c`、`efw_fault_policy_test.c`。
