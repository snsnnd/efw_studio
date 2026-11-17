# EFW 全量解读与问题报告

- 日期：2026-11-17
- 范围：`d:\efw_studio\efw` 工作区（`include/`、`src/`、`tests/`、`examples/`、`catalog/`、`CMakeLists.txt`、`README.md`）
- 分支：`refactor/efw-core-split`（工作区有大量未提交修改；本报告按当前文件内容审阅）
- 方式：逐文件静态阅读 + 交叉引用核对 + 2026-11-17 MSVC 实测
- 限制：静态结论已尽量用实测复核；`git diff` 未逐行审阅。默认配置下 40/40 测试通过，但裁剪/调试构建仍失败（见第 0 节）。
- 修改：未修改任何源码；仅新增本报告。

---

## 0. 实测验证结果（2026-11-17）

环境：Windows 11 + Visual Studio 2022（MSVC 19.38）+ CMake 4.4.4，无 GCC/Clang。

### 0.1 默认配置

- 直接 `cmake -S . -B build/efw` + Debug 构建：**失败**，但失败点在 MSVC 工具链兼容性，不是 EFW 业务逻辑：
  - `C4819`：UTF-8 中文源码在代码页 936 下被 `/WX` 升级为错误；
  - `vcruntime_c11_stdatomic.h`：MSVC 需要 `/experimental:c11atomics` 才完整支持 C11 原子。
- 加上构建参数：

  ```text
  /utf-8 /experimental:c11atomics /wd4701 /wd4459 /wd4244 /wd4127
  ```

  后，全部库、示例和测试可执行文件构建成功，`ctest` 结果：

  ```text
  100% tests passed, 0 tests failed out of 40
  ```

  其中 `/wd4701`、`/wd4459`、`/wd4244`、`/wd4127` 是临时屏蔽 MSVC 的四个告警（原因见 6.2 M13），不是源码修复。

### 0.2 H1 实测：`EFW_ENABLE_COMM=0` 裁剪构建失败

```text
TRIM_BUILD_RC=1
src/io/io_registry.c(9,16): warning C4013: “efw_comm_open_handle”未定义
src/io/io_registry.c(22,16): warning C4013: “efw_comm_close_handle”未定义
```

与 H1 的静态分析完全一致：CMake 仍编译 `io_registry.c`，而 COMM 头文件被宏排除。`/WX` 将其升级为错误。

### 0.3 H2 实测：`EFW_ENABLE_DEBUG_BUILD=ON` 构建失败

```text
DEBUG_BUILD_RC=1
src/debug/efw_debug.c(242,5): warning C4996: 'strncpy' 不安全（/WX 升级为错误）
src/debug/efw_debug.c(393,71): error C2039: "ctx" 不是 "efw_algo_ops_t" 的成员
src/debug/efw_debug.c(395,65): error C2039: "name" 不是 "efw_algo_ops_t" 的成员
src/debug/efw_debug.c(403,64): error C2039: "name" 不是 "efw_algo_ops_t" 的成员
src/debug/efw_debug.c(449,22): error C2065: "g_sm_debug_count": 未声明的标识符
src/debug/efw_debug.c(450,22): error C2065: "g_sm_debug": 未声明的标识符
include/efw/debug/litetune/include/lt_registry.h(272,41): warning C4310: 类型强制转换截断常量值
include/efw/debug/litetune/include/lt_init.h(156,78): warning C4310: 类型强制转换截断常量值
src/debug/efw_debug_litetune_trace.inc(74,78,82): warning C4996: 'sscanf' 不安全
src/debug/efw_debug_litetune_params.inc(146,43): warning C4090: 不同的 “const” 限定符
```

这比静态报告发现的更多：`efw_algo_ops_t` 已经改成首成员 `efw_compute_base_t base`，但 `efw_debug.c` 仍在用 `ops->name` / `ops->ctx` 旧字段。调试构建当前是**多处真实编译错误**，不只是 `g_sm_debug`。

### 0.4 实测结论

- 默认全功能配置：40/40 测试通过，说明核心 handle/lifecycle/module/scheduler/event/device/algorithm 主路径在 MSVC + C11 flags 下是自洽的。
- 报告中的 H1、H2 均为**确证**，不是推测。
- M13（MSVC 构建参数/告警）是这次实测新增的问题。

---

## 1. 一句话理解

EFW 是一个 **C11、静态分配、无 malloc、按能力分层** 的嵌入式固件框架。它用三样东西把各层粘起来：

1. **注册表 + 名称**：配置期按名字注册对象；
2. **numeric handle + epoch**：运行期只传 32 位 handle，不再做字符串查找；
3. **全局生命周期状态机**：配置、冻结、运行、维护、安全停机，所有 API 都受状态门禁。

应用层再包一个 `efw_app_*`，把 Module 和 Scheduler 组合成“prepare → start → step → stop”的函数式应用。

---

## 2. 目录地图

```
include/efw/            公共头文件（应用只应包含这里）
  core/                 common/config/handle/lifecycle/init/dependency/diagnostic
                        event/channel/mailbox/execution_guard
  io_base.h             HAL/COMM 共同基类
  hal/ comm/ io.h       IO 层
  device_base.h         Sensor/Actuator 共同基类
  device/ devices.h     设备层与 5 个传感器 + 电机
  compute_base.h        Algorithm 共同基类
  algorithm/ compute.h  算法注册表 + PID/滤波/斜坡/估计器
  logic.h               状态机（值类型，无注册表）
  module/ module.h      模块生命周期注册表接口
  app/runtime.h         函数式应用运行时
  platform/ platform.h  平台后端契约；host.h 宿主模拟
  tools.h               debug/litetune 聚合入口
  debug/                调试监控点 + LiteTune 协议
src/
  core/                 lifecycle/init/dependency/registry 模板/scheduler/event
                        channel/mailbox/diagnostic/execution_guard/command
  io/ hal/ comm/        IO 注册表、STM32 适配、异步 HAL
  device/               Sensor/Actuator 注册表 + 内置驱动
  algorithm/            算法注册表 + 6 个内置算法
  logic/                状态机
  module/               模块注册表与生命周期
  app/runtime.c         函数式应用
  platform/             platform.c + host.c
  debug/                调试核心/快速版/异步版/运行时采集/LiteTune 适配
  internal/             注册表/队列/handle 等内部模板
  efw_all.c             Keil/裸机单编译单元入口
tests/                  34 个宿主测试（CMake 注册）
examples/functional_app.c
catalog/                Studio 使用的组件 JSON 目录
CMakeLists.txt          分层静态库 + 测试注册
```

---

## 3. 六个核心机制

### 3.1 全局生命周期

`include/efw/core/lifecycle.h` 定义唯一权威状态机：

```
RESET -> CONFIGURING -> FROZEN -> RUNNING -> MAINTENANCE -> SAFE_STOP
```

- **CONFIGURING**：唯一允许 register / get_handle / bind / add dependency 的阶段。
- **FROZEN**：模块按依赖顺序 init/start 的过渡态。
- **RUNNING**：业务 read/write/run/step。
- **MAINTENANCE**：停机过渡，业务操作被拒绝。
- **SAFE_STOP**：终态；只有 stop/disable/reset/close 放行；恢复必须重新 `efw_app_prepare()`。

入口关系：

- `efw_init()`：递增 epoch、重置 platform、清诊断、初始化 dependency/module/event/scheduler，进入 CONFIGURING。
- `efw_app_prepare()`：入口执行 `efw_init()`，再调用平台初始化；之后才能注册各层对象。
- `efw_app_start()`：`module_init_all()` → CONFIGURING→FROZEN → `module_start_all()` → RUNNING。
- `efw_app_step()`：只在 RUNNING 调用 `efw_scheduler_tick(0)`。
- `efw_app_stop()`：RUNNING→MAINTENANCE → 逆序停模块 → SAFE_STOP。

模块自身还有一套 `REGISTERED → INITIALIZED → STARTED → STOPPED`，与全局状态机独立；`efw_module_poll_all()` 和 Scheduler bridge 不能同时驱动同一个 Module。

### 3.2 handle / epoch

`include/efw/core/handle.h`：

```
bit 31..24  tag        (1=HAL, 2=COMM, 3=SENSOR, ...)
bit 23..12  generation (12 位，1..4094 可用)
bit 11..0   index+1    (12 位，0 无效)
```

- 每个注册表有独立 tag，handle 不能跨注册表混用。
- 每个槽位有 generation；detach 时 generation 前进，旧 handle 失效。
- `efw_lifecycle_init()` 递增全局 epoch；`efw_handle_registry_is_current()` 要求 `registry->epoch == 当前 epoch`，因此 `efw_init()` / `efw_app_prepare()` 之后旧 handle 全部失效。
- generation 到 4095 的槽位会被标记 retired，永不回绕；如果换 backing store 且 seed 已到 4095，重新 init 会返回 `EFW_ERR_FULL`。

### 3.3 注册表模板

`src/internal/registry.h` + `src/internal/registry.c` 是所有 HAL/COMM/Sensor/Actuator/Algorithm 注册表的共同骨架：

```
entries[]  名称 + kind
pool[]     ops 指针
handles    handle 槽位
enumerating 枚举互斥标志
```

- 名称查找是线性 `strcmp`，但只在配置期和绑定查询使用。
- 运行时通过 `*_get_by_handle()` 直接槽位解析。
- 枚举期间 `enumerating=1`，注册/查找/枚举重入会返回 BUSY。
- `efw_registry_remove()` 用“末尾填洞”，顺序不保证保持。

### 3.4 依赖图

`src/core/dependency.c` 是一张固定容量的有向边表（默认 64 条）：

- 边 = dependent(kind,name) → dependency(kind,name)。
- 加边前做 DFS 环检测；节点上限 `2*MAX_EDGES+2`。
- HAL/COMM/Sensor/Actuator/Module/Scheduler/Algorithm 共用同一张图。
- 设备注册会为主 IO 与每个 extra IO 建立依赖边；COMM→HAL、Module→Module、Scheduler bridge→Module 也建边。
- 删除对象前检查 `has_dependents()`，有下游引用则返回 BUSY。

### 3.5 执行互斥

`src/core/execution_guard.c` 是一个非阻塞的 `atomic_flag`：

- Module 用一把 guard 覆盖 init/start/stop/poll；
- App 运行时用另一把 guard 覆盖 prepare/start/step/stop；
- Algorithm 每个实例一把 guard，防止同一算法重入；
- Line follower 每个实例一把 guard，防止 update 重入。

拿不到 guard 时返回 BUSY，不阻塞、不自旋。

### 3.6 故障升级

`include/efw/platform/platform.h` 定义三种 backend action：

```
SAFE_STATE / WATCHDOG_TRIP / REQUEST_RESET
```

Module、Scheduler、App 各自有 fault policy 和 observer：

- Module：init/start/stop/poll 回调错误；
- Scheduler：callback failure / budget overrun / deadline miss / safety escalation；
- App：prepare/start/step/stop/add_module 等边界错误。

策略是 opt-in 的；开启后，fault 触发一次 backend action，observer 同步调用。

---

## 4. 分层解读

### 4.1 core

| 文件 | 职责 | 关键点 |
|---|---|---|
| `core/lifecycle.c` | 全局状态机与 epoch | 合法转换单向；SAFE_STOP 无出边；进入 SAFE_STOP 时调用 backend SAFE_STATE |
| `core/init.c` | 总初始化 | `efw_platform_reset` → lifecycle → dependency → module → event → scheduler |
| `core/dependency.c` | 依赖图 | 固定边表、配置期环检测 |
| `core/scheduler.c` | 周期调度 | 静态任务槽、uint32 时间、统计/截止期/超限/故障策略 |
| `core/event.c` | 同步 topic + 固定事件队列 | topic 发布在 RUNNING 同步回调；队列多生产者/单消费者，临界区保护 |
| `core/channel.c` | SPSC 无锁通道 | C11 acquire/release，调用方提供存储 |
| `core/mailbox.c` | 最新值邮箱 | 覆盖式发布，sequence 检测更新，reader 统计 missed |
| `core/diagnostic.c` | 最近错误 + 环形历史 | 只保存字符串指针，不复制 |
| `core/command.c` | 行式命令台 | 静态行缓冲，内置 help/status/echo |
| `core/execution_guard.c` | 执行 owner | 非阻塞 atomic_flag |
| `internal/registry.c` | 注册表模板 | 名称 + pool + handle + 枚举互斥 |

Scheduler 的关键行为：

- 刚 resume 的任务会在下一次 tick 立即释放一次（`release_pending`），这是例程 `functional_app` 首次 t=0 就能运行的原因。
- 每次 tick 每个任务最多执行一次；迟到多个周期只执行一次，其余记入 `missed_releases`。
- 预算默认 `budget_us ? budget_us : period_ms*1000`；截止期默认 `deadline_ms ? deadline_ms : period_ms`。
- SAFETY 关键性会强制 FAIL_TICK，并置 `SAFETY_ESCALATION`。

### 4.2 IO：HAL / COMM

- `hal_registry.c`：注册、类型校验、名称绑定、read/write/ioctl。
- `comm_registry.c`：注册时校验 `hal_name` 存在并建立 COMM→HAL 依赖边；send/recv 必填。
- `io_registry.c`：根据 handle tag 分派 open/close；HAL 的 close 是空操作。
- `hal/async.c`：应用拥有 request，HAL 提供 start/cancel；slot claim/finish 把 ISR 完成回传到 request 状态机。
- `hal_adapter_stm32.c`：GPIO/ADC/PWM/UART/I2C/SPI/TIM 的 STM32 HAL 适配，仅 `EFW_BACKEND_STM32` 下编译。

### 4.3 devices

- `sensor_registry.c` / `actuator_registry.c`：注册时校验 kind、name、必填 read/write、IO tag；注册后为每个 IO 建依赖边。
- `device_io.c`：主 IO + `extra_io[]` 的统一校验与依赖建模。
- `sensor/*.c`：内置传感器大多只是 `efw_sensor_read_handle` 的类型安全包装；真正读硬件由用户 read 回调完成。
- `line_tracking.c`：除包装外还包含加权误差、二值误差、active mask 和 line follower 高层闭环。
- `actuator/motor.c`：符号拆分、差速、限速差速、失败安全停机。

### 4.4 compute

- `algorithm_registry.c`：名称注册、handle 执行、每实例执行 guard、reset。
- `pid.c`：位置式 PID + 前馈 + 积分限幅 + anti-windup；输入/状态/输出都做 finite 检查。
- `ramp.c`：升降速率分离的斜率限制。
- `low_pass.c`：一阶 EMA，首次 sample 自动初始化。
- `moving_average.c`：O(1) 增量滑动均值。
- `encoder_speed.c`：前后 count 差分，含 uint32 模差处理。
- `attitude_complementary.c`：accel atan2 + gyro 积分互补融合。

### 4.5 logic

- `state_machine.c`：值是 `efw_sm_context_t`，由调用方持有，框架不保存全局指针、不提供注册表。
- 状态定义/转移表都是调用方静态数据；`on_enter/on_tick/on_exit` 可空。
- 转移按 priority 选最高；同优先级后出现的规则覆盖前面的规则。
- `timeout_ms` 和 `condition` 是 OR 关系。

### 4.6 tools / debug / LiteTune

- `efw_debug.c`：监控点表（名称、类型、value_ptr、param_id、writable/min/max），注册期冻结；`efw_debug_update` 目前只做可读性校验。
- `efw_debug_fast.c`：增量脏位图 + 双缓冲，适合高频采集。
- `efw_debug_async.c`：SPSC 环形缓冲，主循环写、DMA/ISR 完成回传。
- `efw_debug_runtime.c`：任务/模块/topic/dataflow 运行时统计与二进制快照。
- `efw_debug_litetune.c`：把 debug 点映射成 LiteTune 参数/日志/命令注册表；可写参数采用两级提交：
  - PARAM_SET 先写入 `g_litetune_staging`；
  - 应用在安全周期调用 `efw_debug_litetune_sync_all()` 才写回 `value_ptr`。
- LiteTune 本体是 stb 风格 header-only：COBS 帧、CRC16、TX 槽位/队列、RX 环形缓冲、参数/命令/遥测注册表、discover 协商。
- 调试层默认关闭（`EFW_ENABLE_DEBUG=0`、`EFW_ENABLE_LITETUNE=0`），Keil 聚合入口仍会编译 LiteTune 的 stub。

### 4.7 app / platform

- `app/runtime.c`：函数式应用；一个 epoch 只允许一个活动 app；execution guard 保证 step/start/stop/add_module 互斥。
- `platform/platform.c`：保存 platform ops；critical section、memory barrier、ISR 查询、时间、cycle counter、fault action。
- `platform/host.c`：宿主模拟时钟、cycle counter、ISR 标志、临界区嵌套深度统计。临界区是全局 atomic_flag + thread-local 递归深度。

### 4.8 聚合入口与构建

- `src/efw_all.c`：Keil/裸机单编译单元；按 `EFW_ENABLE_*` 选择要 include 的 `.c`，并对同名 static 函数做少量重命名。
- `CMakeLists.txt`：按 core/io/devices/compute/logic/tools/platform_host 建静态库，再建 `efw` INTERFACE 聚合；测试目标单独编译。
- 测试覆盖：生命周期、handle、注册表、依赖、设备、算法、命令、事件、SPSC、mailbox、并发、长跑、STM32 UART 适配、fuzz、聚合链接、全量链接。

---

## 5. 三条典型调用链

### 5.1 启动链

```
efw_app_prepare()
  -> efw_init()
       -> platform_reset
       -> lifecycle_init (epoch++)
       -> lifecycle_transition(CONFIGURING)
       -> dependency_init / module_registry_init / event_init / scheduler_init
  -> platform_init()   (安装时间、临界区、ISR 查询、fault action)
  -> scheduler_set_time_providers()

efw_hal_registry_init() -> efw_comm_registry_init() -> sensor/actuator/algo init
efw_app_add_module()   -> module_register + scheduler bridge (周期 > 0 时)
efw_app_add_dependency()
efw_app_start()
  -> module_init_all()  (CONFIGURING)
  -> transition(FROZEN)
  -> module_start_all()
       -> 每个模块 start 回调
       -> scheduler resume (release_pending)
  -> transition(RUNNING)
efw_app_step() -> scheduler_tick(0)
  -> 到期任务回调 -> module_poll_at -> module->poll
```

### 5.2 设备数据链

```
sensor read 回调 (用户实现)
  -> efw_sensor_read_handle
       -> handle 解析 (tag/generation/epoch)
       -> ops->read(ctx, out, size)

line follower:
  sensor_read -> error_weighted/binary -> PID -> motor set_speed (差速 + clamp)
```

### 5.3 调试链

```
应用注册监控点
  -> efw_debug_register_custom / register_writable / register_efw_*

efw_debug_litetune_init()
  -> 遍历 debug 点，构建 lt_param_desc / lt_log_field
  -> lt_init + lt_register_param/log/cmd + lt_register_complete

Host DISCOVER
  -> lt_init_handle_discover -> 协商 features/peer frame
  -> 入队 REGISTER_BEGIN / LOG_LAYOUT / PARAM_DESC / CMD_DESC / REGISTER_END
  -> lt_tx_try_send -> COBS -> send

Host PARAM_SET
  -> COBS/CRC 解码 -> lt_params_handle_param_set
  -> 校验 writable/min/max -> 写 staging -> 回响应
应用安全周期
  -> efw_debug_litetune_sync_all() -> staging 写回真实变量
```

---

## 6. 问题清单

> 严重度定义：
> - **高**：默认/文档推荐配置下可能编译失败，或核心控制行为方向错误。
> - **中**：特定配置/平台/并发条件下功能错误、内存安全风险，或重要契约不一致。
> - **低**：边界、文档、可维护性、测试覆盖问题，通常不阻塞主路径。

### 6.1 高优先级

#### H1. CMake 下按 README 关闭 COMM 或 HAL，`efw_io` 会编译失败

**证据**

- `CMakeLists.txt:57-64` 无条件把 `src/io/io_registry.c` 编进 `efw_io`。
- `src/io/io_registry.c:3-26` 无条件分派：
  - `efw_hal_init_device_handle`（HAL）
  - `efw_comm_open_handle` / `efw_comm_close_handle`（COMM）
- `include/efw/io.h:14-20` 只在 `EFW_ENABLE_HAL` / `EFW_ENABLE_COMM` 为 1 时包含对应头文件。
- `README.md:132` 明确把 `#define EFW_ENABLE_COMM 0` 作为裁剪示例。
- `src/efw_all.c:58-60` 对聚合入口做了 `#if EFW_ENABLE_HAL && EFW_ENABLE_COMM` 保护，但 CMake 源列表没有。

**触发场景**

- 使用 CMake 构建，设置 `EFW_ENABLE_COMM=0`（HAL 保持 1）：
  - `efw_comm_open_handle` / `efw_comm_close_handle` 未声明、未定义；
  - 在 `-Wall -Wextra -Wpedantic -Werror` 下会直接编译失败（即使放过隐式声明，链接也会失败）。
- 设置 `EFW_ENABLE_HAL=0`（且关闭所有依赖项）同理，HAL 分派也会失败。

**影响**

README 推荐的最常用裁剪组合（关 COMM）在 CMake 路径不可用；只有 Keil/`efw_all.c` 路径能正确处理。

**建议**

- CMake 按宏条件选择 `io_registry.c` 源，或在 `io_registry.c` 内部用 `#if EFW_ENABLE_HAL/COMM` 包住对应 case。
- 增加一个 `EFW_ENABLE_COMM=0` 的 CI 编译矩阵。

---

#### H2. 打开 `EFW_ENABLE_DEBUG_BUILD` 后，`efw_debug.c` 默认配置下无法编译

**证据**

- `CMakeLists.txt:6` 定义 `EFW_ENABLE_DEBUG_BUILD`；`:120-139` 打开时把 `src/debug/efw_debug.c` 加入 `efw_tools`，并定义 `EFW_ENABLE_DEBUG=1`。
- `include/efw/core/config.h:157-159` 中 `EFW_ENABLE_STATE_MACHINE` 默认为 1。
- `src/debug/efw_debug.c:448-451`：

```c
#if EFW_ENABLE_STATE_MACHINE
    g_sm_debug_count = 0;
    memset(g_sm_debug, 0, sizeof(g_sm_debug));
#endif
```

但全仓库没有任何 `g_sm_debug` / `g_sm_debug_count` 的定义（Grep 只命中这两处引用）。

- 同一文件 `src/debug/efw_debug.c:277-290` 还有 `static uint32_t debug_hash_string(...)`，在状态机开启时定义但从未使用；`-Wall` 的 `-Wunused-function` + `-Werror` 会再报一个错误。

**触发场景**

```
cmake -S efw -B build/efw -DEFW_ENABLE_DEBUG_BUILD=ON
cmake --build build/efw
```

默认配置（状态机=1）下，`efw_debug.c` 先因 `g_sm_debug` 未声明失败；即使补上变量，`debug_hash_string` 未使用仍会失败。

实测（MSVC 19.38）还确认了同一构建里的其他阻塞点：

- `src/debug/efw_debug.c:393` / `:395` / `:403` 仍按旧字段 `ops->ctx` / `ops->name` 访问 `efw_algo_ops_t`；重构后这些字段在 `ops->base` 中（`efw_compute_base_t`），这是硬编译错误。
- `src/debug/efw_debug.c:242` 的 `strncpy` 在 MSVC `/W4 /WX` 下触发 C4996。
- LiteTune 调试集成还有 C4310（`lt_registry.h:272`、`lt_init.h:156`）、C4996（`sscanf`）、C4090（`params.inc:146`）等告警，均在 `/WX` 下阻断构建。

因此 H2 不是“一个变量漏定义”，而是**调试模块整体没有跟随 `efw_compute_base_t` 重构一起更新**。

**影响**

调试构建整体不可用；`efw_debug_litetune_test` 也永远不会被构建。因为默认构建不打开该选项，CI 很容易漏掉。

**建议**

- 补全状态机调试快照数组，或删除这段未完成的代码；
- 删除/使用 `debug_hash_string`；
- 在 CI 中加一个 `EFW_ENABLE_DEBUG_BUILD=ON` 的编译任务。

---

#### H3. 循迹“加权误差”和“二值误差”方向相反，`binary_mode` 会把车转向远离黑线

**证据**

- 文档约定：`src/device/sensor/line_tracking.c:24` 和 `include/efw/device/sensor/line_tracking.h:29` 都写“error > 0 表示黑线偏右”。
- 加权误差实现：`src/device/sensor/line_tracking.c:90-108`，`error = Σ(weight[i] × value[i]) / Σ(value[i])`。
- 二值误差实现：`src/device/sensor/line_tracking.c:149-169`，对检测到线的通道取 `error_table[i]` 平均。
- 仓库自己的测试使用 {通道0=100, 通道1=0}、weights={-1,+1}，期望 error=-1：
  - `tests/efw_device_contract_test.c:39-40`（100, 0）
  - `:100`（weights）
  - `:144`（`error + 1.0f < 0.0001f`）
- 按文档，通道1=0 是黑线在右侧，但测试期望 error=-1，不是 +1。
- line follower 对两种模式使用同一个 PID 和同一套左右轮公式：
  - `src/device/sensor/line_tracking.c:342-346` 选择 weighted/binary
  - `:353-386` PID → 左右轮

**推导**

以 `weights={-1,+1}`、`error_table={-1,+1}` 为例，黑线在右侧：

- 加权模式：右侧 value 低（0），左侧高（100）→ `(100×(-1)+0×1)/100 = -1`。
- 二值模式：channel 1 达到 active_value → `error_table[1] = +1`。

两者符号相反。line follower 的差速公式是 `left = base - turn`、`right = base + turn`：

- 加权模式：error=-1 → Kp>0 时 turn<0 → 左轮 faster、右轮 slower → 向右转 → 朝黑线，正确。
- 二值模式：error=+1 → turn>0 → 右轮 faster → 向左转 → 远离黑线。

**结论**

这不是“文档小错”，而是两种模式的数据契约不一致；使用 `binary_mode=1` 的循迹应用很可能直接反向。仓库没有任何 `efw_line_tracking_error_binary` 的方向测试。

**建议**

- 明确唯一符号约定（建议“正=黑线在右”），然后：
  - 要么把加权误差取反（或使用 `max_value - value` 作为权重）；
  - 要么把二值 `error_table` 的符号约定反过来。
- 修正 `line_tracking.c` / `line_tracking.h` 的注释。
- 增加两个模式的同位置方向测试，并断言左右轮速度/方向。

---

#### H4. 电机差速的 `turn` 符号文档与实现相反

**证据**

- 实现：`src/device/actuator/motor.c:128-129`（以及 `:166-167` 的限速版本）

```c
left_speed  = base_speed - turn;
right_speed = base_speed + turn;
```

- 文档：`src/device/actuator/motor.c:20` 写“turn>0 → 左减速右加速 → 右转”；`include/efw/device/actuator/motor.h:24` 写“turn 正=右转, 负=左转”。

**推导**

标准差速驱动中，右轮比左轮快会使车体逆时针旋转，也就是**左转**。因此当前公式下 `turn>0` 实际是左转，文档写反了。

**影响**

- 用户按文档给 `turn=+x` 期望右转，实际会左转。
- 与 H3 叠加时，加权模式的两个符号错误刚好抵消（所以默认加权模式“看起来能跑”），但二值模式会暴露为反方向。这也是为什么 H3 很容易被漏掉。

**建议**

二选一，不能只改注释：

1. 保留公式，把文档改成“正=左转”；或
2. 保留“正=右转”的约定，把公式改成 `left = base + turn, right = base - turn`。

然后同步修改 line follower 和所有示例/测试。

---

### 6.2 中优先级

#### M1. CMake 目标与 `EFW_ENABLE_*` 裁剪宏不一致，尺寸裁剪只在聚合入口成立

README 的尺寸表按 `EFW_ENABLE_*` 计算，但 CMake 源列表并没有按这些宏裁剪：

| 宏 | CMake 行为 | 证据 |
|---|---|---|
| `EFW_ENABLE_ASYNC_IO` | `channel.c`/`mailbox.c` 始终编进 `efw_core` | `CMakeLists.txt:35-47`；两个 `.c` 内部无该宏的 `#if` |
| `EFW_ENABLE_COMMAND` | `command.c` 始终编进 `efw_tools` | `CMakeLists.txt:117`；`src/core/command.c` 无该宏的 `#if` |
| `EFW_ENABLE_HAL_STM32` | `hal_adapter_stm32.c` 始终编进 `efw_io`，文件只看 `EFW_BACKEND_STM32` | `CMakeLists.txt:61`；`src/hal/hal_adapter_stm32.c:8` |
| `EFW_ENABLE_DEBUG_FAST/ASYNC/RUNTIME` | `EFW_ENABLE_DEBUG_BUILD=ON` 时四个调试源全部加入，不看子开关 | `CMakeLists.txt:120-139` |
| `EFW_ENABLE_SENSOR` / `EFW_ENABLE_ACTUATOR` 都关 | `device_io.c` 仍编进 `efw_devices` | `CMakeLists.txt:72-83` |

**影响**

- README 的 “关掉一个模块等于把它的 `.c` 从编译单元里移除，不占 ROM/RAM” 只对 Keil/`efw_all.c` 路径严格成立。
- 用 CMake 做尺寸评估或量产裁剪时，`ASYNC_IO`、`COMMAND`、`HAL_STM32`、调试子项不会按预期消失，尺寸表可能对不上。
- 更严重的是 H1 的 HAL/COMM 组合会直接编译失败。

**建议**

- CMake 用 `target_sources` 条件列表，或让每个 `.c` 内部用与其宏对应的 `#if` 包住整个文件（与 Keil 路径一致）。
- 在 README 中明确：尺寸表基于 `efw_all.c` 单编译单元；CMake 路径的裁剪以 CMake 选项为准。

---

#### M2. LiteTune COBS 解码边界检查先截断到 `uint16_t`，大帧下可能越界读

**证据**

`include/efw/debug/litetune/include/lt_cobs.h:146`：

```c
if ((uint16_t)(read_index + (uint16_t)code - 1u) > input_len) {
    return LT_STATUS_BAD_PAYLOAD;
}
```

`read_index`、`code`、`input_len` 都是 16 位量；`read_index + code - 1` 在 32 位 `unsigned int` 中计算后，被强制截断回 `uint16_t` 再比较。

**触发条件**

- `input_len` 接近 65535；
- 末尾附近有一个较大的 `code`；
- 例如 `read_index=65500, code=255`：真实需要读到 65753，截断后变成 217，217 > 65535 为假，检查通过；随后循环从 `input[65500]` 读 254 字节，越界约 218 字节。

**可达性**

- 默认 `LT_RAW_FRAME_SIZE=256`，RX 路径的 encoded buffer 只有 `LT_WIRE_FRAME_SIZE`（约 260），默认配置下不可达。
- 但 `lt_cobs_decode` 是公开 API；且 `lt_config.h:109-114` 允许把 `LT_RAW_FRAME_SIZE` 配到 65535，此时 RX 编码缓冲也变大，网络输入即可触发。

**建议**

用 `uint32_t`/`size_t` 做加法和比较，或先检查 `code - 1 > input_len - read_index` 再进入循环；增加大帧/畸形 COBS 的 fuzz 测试。

---

#### M3. STM32 GPIO 名字解析存在越界读和未定义移位，F/G/H 口未开时钟

**证据**

`src/hal/hal_adapter_stm32.c:69-79`：

```c
static uint16_t gpio_pin_from_name(const char *name) {
    if (name[0] == 'P' && name[2] >= '0' && name[2] <= '9') {
        int pin = name[2] - '0';
        if (name[3] >= '0' && name[3] <= '9') {
            pin = pin * 10 + (name[3] - '0');
        }
        return (1 << pin);
    }
    return 0;
}
```

问题：

1. 未检查 `strlen(name) >= 3`。传入 `"P"` 时，`name[2]` 已经越过字符串结尾的 `'\0'`，是越界读（UB）。
2. `pin` 只受两个十进制数字限制，最大 99；`1 << pin` 在 `pin >= 32` 时是未定义行为。
3. STM32 的 `GPIO_PIN_x` 只到 15（部分封装更少），`pin > 15` 本应拒绝。
4. `gpio_port_from_name`（`:81-95`）同样没有长度检查。
5. 端口映射表包含 F/G/H（`:50-65`），但 `efw_hal_gpio_init` 只使能 A-E 的时钟（`:109-113`）；使用 GPIOF/G/H 时外设不会被时钟使能。

**建议**

- 先 `strlen`/逐字符解析，要求 `P` + 端口字母 + 1~2 位数字且完整结束；
- 限制 `pin <= 15`，并检查 `1u << pin` 在合法范围；
- 为 F/G/H/I/J/K 补 `__HAL_RCC_GPIOx_CLK_ENABLE()` 或明确返回 UNSUPPORTED；
- 增加 GPIO 名字解析的单测（当前测试只覆盖 UART 适配，没有 GPIO 行为测试）。

---

#### M4. `efw_app_stop()` 从 CONFIGURING/FAILED 返回成功时，全局状态不进入 SAFE_STOP

**证据**

- 文档：`include/efw/core/lifecycle.h:62` 明确写“成功停机后全局进入 SAFE_STOP”。
- 实现：`src/app/runtime.c:303-317` 只在全局状态为 RUNNING 时先转 MAINTENANCE；成功停模块后，只有 MAINTENANCE 才转 SAFE_STOP。
- 如果从 CONFIGURING（prepare 后尚未 start）或 FAILED 调用 stop，`module_stop_all()` 成功，但 `efw_lifecycle_get_state()` 仍是 CONFIGURING/FROZEN，函数返回 EFW_OK，app 状态变为 STOPPED。
- 测试也记录了这个行为：`tests/efw_functional_app_test.c:124-126` 在 prepare 后直接 `efw_app_stop() == EFW_OK`，不检查全局状态。

**影响**

- 依赖“stop 成功 ⇒ 全局 SAFE_STOP”的应用会判断错；
- 之后如果不重新 prepare，可能仍在 CONFIGURING/FROZEN，其他模块注册/生命周期行为与 SAFE_STOP 不同。

**建议**

- 要么在 stop 成功时把全局状态推进到 SAFE_STOP（从 CONFIGURING/FROZEN 需要定义合法路径），
- 要么修正文档，明确“只有 RUNNING 起停才进入 SAFE_STOP；配置期 stop 只是释放 app 所有权”。

---

#### M5. `efw_debug_litetune_init()` 在未调用 `efw_debug_init()` 时会“成功但导出空注册表”

**证据**

- `src/debug/efw_debug_litetune.c:198-230`：初始化流程直接调用 `build_litetune_registries()`，没有检查 debug 模块是否已初始化。
- `src/debug/efw_debug_litetune_params.inc:141-153`：`build_litetune_registries()` 通过 `efw_debug_foreach_point()` 收集点。
- `src/debug/efw_debug.c:561-578`：`efw_debug_foreach_point()` 在 `debug_is_current()` 为假时直接返回，不报错。
- 初始化成功后会设置 `g_litetune_ready=1`；此后 `register_point_with_access()` 在 `EFW_ENABLE_LITETUNE` 下返回 FROZEN（`efw_debug.c:214-216`），应用再想补注册监控点也会被拒绝。

**影响**

设备端报告“LiteTune 已就绪”，但主机看到的参数/日志布局为空；应用无法在之后补充监控点，只能重新 `efw_app_prepare()`。

**建议**

- `efw_debug_litetune_init()` 显式要求 debug 已初始化（例如调用 `efw_debug_get_stats()` 检查 NOT_READY），或在文档/头文件中写明调用顺序；
- 至少在 `efw_debug_point_count()==0` 且期望有参数时返回 `EFW_ERR_NOT_READY`，而不是静默成功。

---

#### M6. 同一个 `ops` 指针用两个名字注册，会产生“共享 handle、删除一个导致另一个失效”的问题

**证据**

- `src/internal/registry.c:59-69`：只按名称查重，不检查 `ops` 指针是否已注册。
- `include/efw/core/handle.h:141-154`：`efw_handle_registry_attach()` 发现同一个 `object` 已 active 时直接返回 EFW_OK，不会新建槽位。
- `src/internal/registry.c:119-137`：`efw_registry_remove()` 删除名称时调用 `efw_handle_registry_detach(object)`，该对象只有一个 handle 槽位。

**触发场景**

```c
efw_hal_register(&same_hal_ops_as("a"));
efw_hal_register(&same_hal_ops_as("b"));  // 成功
efw_hal_unregister("a");                    // detach object
// 此时 "b" 仍在 entries 中，但通过 "b" get_handle 会失败
```

**影响**

- 看起来注册了两个 HAL，实际只有一个 handle 所有权；
- 删除任意一个名称会同时使另一个名称的 handle 失效；
- Module 层也使用同样的模板，存在相同问题。

**建议**

- 注册时检查 `ops` 指针是否已作为不同名称存在，返回 `EFW_ERR_ALREADY_EXISTS`；
- 或让 handle registry 支持同一对象多个槽位（但这样 handle 语义要重新定义，通常不推荐）。

---

#### M7. 公开宏 `EFW_DEBUG_FAST_UPDATE_TIMED()` 引用了未声明的 `g_debug_fast`

**证据**

`include/efw/debug/efw_debug_fast.h:199-205`：

```c
#define EFW_DEBUG_FAST_UPDATE_TIMED() do { \
    uint32_t _start = efw_debug_get_us(); \
    efw_debug_fast_update(); \
    g_debug_fast.stats.update_us = efw_debug_get_us() - _start; \
} while(0)
```

`g_debug_fast` 定义在 `src/debug/efw_debug_fast.c:22`，头文件中没有 `extern` 声明；而且当 `EFW_DEBUG_ENABLE==0` 时，`.c` 里根本没有这个变量。

**影响**

任何用户代码直接使用该宏都会编译失败（未声明标识符），Release 构建更明显。

**建议**

- 改为调用一个公开函数（如 `efw_debug_fast_set_update_us()`），或删除该宏；
- 如果保留，在头文件加 `extern efw_debug_fast_t g_debug_fast;`，并确保 Release 分支也定义。

---

#### M8. App 层把“调用者参数错误”也当成 fault，可能触发已配置的 RESET/WATCHDOG action

**证据**

- `src/app/runtime.c:137-143`：`app_functional_leave()` 对任何非 OK 状态调用 `app_report_fault()`。
- `src/app/runtime.c:92-104`：`app_report_fault()` 直接执行 `efw_platform_apply_fault_policy(&g_app_fault_policy)`。
- `src/app/runtime.c:159-161`：`efw_app_prepare()` 在参数校验失败时走 `app_functional_leave(..., EFW_ERR_INVALID)`。
- 同理 `efw_app_add_module()` 的 `!module || !out_handle` 等参数错误也会走 fault。

**触发场景**

平台已初始化、`efw_app_set_fault_policy()` 配置了 `REQUEST_RESET` 或 `WATCHDOG_TRIP`，应用在 CONFIGURING 传入一个 NULL 参数（调用者 bug），就会执行 backend reset/watchdog。

**影响**

参数校验错误导致整机复位/看门狗，调试困难；与 Module/Scheduler 只对回调错误触发 fault 的行为不一致。

**建议**

- 区分“参数错误/调用顺序错误”和“运行时故障”：前者只写诊断/返回错误，不触发 backend action；
- 或在文档中明确 fault policy 覆盖所有 app API 错误，并让用户自行承担风险。

---

#### M9. LiteTune RX 溢出路径在 ISR 与主循环之间共享无保护状态

**证据**

- ISR 路径 `include/efw/debug/litetune/include/lt_rx.h:239-255`：
  - 帧过长或环形缓冲满时，ISR 直接写 `lt_rx_process_encoded_len_ = 0` 和 `lt_rx_process_drop_until_delim_ = 1`。
- 处理路径 `lt_rx.h:268-340`：
  - 主循环同时读/写这两个变量，且没有 `LT_CRITICAL_ENTER` 保护。
- 这两个变量不是 atomic，也不是只由一方拥有。

**触发场景**

主循环正在把已收字节拼进 `lt_rx_encoded_frame_` 时，ISR 因溢出把 `lt_rx_process_encoded_len_` 清零、置 drop 标志；主循环随后可能继续写/解码半帧，或跳过本应处理的帧。C11 层面这是数据竞争（UB），实际表现为偶发丢帧/错帧。

**建议**

- 把“溢出/丢弃”信号做成独立的 `volatile`/atomic 标志，由 process 在安全点消费；
- 或让 ISR 只写自己的 `lt_rx_drop_until_delim_`/`current_encoded_len_`，通过环形缓冲里的特殊标记通知 process；
- 增加 ISR 并发/溢出注入测试。

补充：trace 队列 `g_trace_queue` 也只在“同一 task 调用 emit/process”的前提下安全；如果两个任务分别调用 `efw_debug_emit_event` 和 `efw_debug_litetune_process`，存在同样竞争。

---

#### M10. 状态机调试 API 是空壳，与头文件承诺不一致

**证据**

- `include/efw/debug/efw_debug.h:212-220` 声称 `efw_debug_register_efw_state_machines()` 会“自动遍历状态机注册表”。
- `src/debug/efw_debug.c:628-631` 直接 `return 0;`。
- `include/efw/logic.h:8-9` 明确说状态机是值类型、没有注册表。
- `src/debug/efw_debug.c:304-306` 的 `update_dynamic_debug_points()` 为空。
- `src/debug/efw_debug.c:277-290` 的 `debug_hash_string()` 从未使用（也是 H2 的编译错误来源之一）。

**影响**

用户按头文件调用 `efw_debug_register_all_efw()`，会以为状态机也被监控，实际没有；同时留下死代码。

**建议**

- 删除该 API 或明确返回 `EFW_ERR_UNSUPPORTED`；
- 如果要做状态机监控，需要应用显式注册每个 `efw_sm_context_t` 的当前状态/时间，而不是“遍历注册表”。

---

#### M11. 多个算法的错误码文档与实际返回值不一致

**证据**

| 文档 | 实际 |
|---|---|
| `pid.h:141-142`：`dt <= 0` 返回 `EFW_ERR_INVALID` | `pid.c:137-140` 返回 `EFW_ERR_RANGE` |
| `ramp.h:86`：`dt<=0, rate<0` 返回 `EFW_ERR_INVALID` | `ramp.c:85-87` 对 `rate<=0` 返回 `EFW_ERR_RANGE` |
| `low_pass.h:54,77`：`alpha` 越界返回 `EFW_ERR_INVALID` | `low_pass.c:89-90` 返回 `EFW_ERR_RANGE` |
| `attitude_complementary.h:107`：`alpha` 越界返回 `EFW_ERR_INVALID` | `attitude_complementary.c:114-115` 对 `alpha` 越界返回 `EFW_ERR_RANGE` |

**影响**

调用方按文档写 `if (s == EFW_ERR_INVALID)` 会漏掉 `EFW_ERR_RANGE`，错误处理分支失效。

**建议**

统一使用 `EFW_ERR_INVALID`（参数非法）或 `EFW_ERR_RANGE`（数值越界），并同步头文件；`common.h` 已经分别定义了这两个码。

---

#### M12. 设备注册时预声明的依赖边会让注册失败

**证据**

- `src/device/device_io.c:99-117`：
  - 对每个 IO 调用 `efw_dependency_add()`；
  - 如果返回 `EFW_ERR_ALREADY_EXISTS`，会回滚本次新建的边并返回错误；
  - 代码注释自己写“`ALREADY_EXISTS` 往往来自调用方预先声明的依赖，不能在这里删除”，但随后仍然让整个注册失败。
- `src/device/sensor_registry.c:124-129` / `actuator_registry.c:134-139`：依赖建立失败会移除刚注册的设备。

**触发场景**

应用在注册传感器前，已经手动调用 `efw_dependency_add(SENSOR, "enc", HAL, "timer1")`；随后注册同一个传感器，注册失败。

**建议**

- 如果边已存在且端点相同，视为成功（幂等）；
- 或明确文档“设备注册会建立依赖，调用方不要预先重复声明”。

---

#### M13. MSVC 宿主构建缺少必要的 C11 编译选项，且 `/W4 /WX` 被多处告警卡住

**证据（2026-11-17 实测）**

- 默认 MSVC Debug 构建先失败于：
  - `C4819`：UTF-8 中文源码在代码页 936 下无法表示；需要 `/utf-8`。
  - `vcruntime_c11_stdatomic.h` 的 `atomic_bool` 等语法错误；需要 `/experimental:c11atomics`。
- 加上 `/utf-8 /experimental:c11atomics` 后，又依次遇到：
  - `src/module/module_registry.c:1148`：C4701，`module_index` 可能未初始化。控制流上 1145 行已提前返回，属 MSVC 数据流误报，但 `/WX` 会阻断。
  - `tests/efw_algorithm_contract_test.c:29`：C4459，局部变量隐藏全局。
  - `src/hal/hal_adapter_stm32.c:156`：C4244，`uint32_t` → `uint16_t`。`HAL_ADC_GetValue()` 返回 32 位，12 位 ADC 实际安全，但应显式转换。
  - `tests/efw_functional_app_test.c:174`：C4127，条件表达式为常量。
- 临时加 `/wd4701 /wd4459 /wd4244 /wd4127` 后，全部目标构建成功，40/40 测试通过。

**影响**

CMake 的 MSVC 分支目前只加 `/W4 /WX`，没有 `/utf-8`、`/experimental:c11atomics`；默认 Windows 构建不可用，README 也没有说明宿主编译器要求。

**建议**

- 在 `efw_apply_layer_defaults()` 的 MSVC 分支加 `/utf-8 /experimental:c11atomics`；
- 对 C4701 初始化 `module_index = 0` 或重构控制流；对 C4244 显式转换；测试中的 C4459/C4127 做小修；
- 或在 README 明确“CMake 宿主构建只支持 GCC/Clang，MSVC 未验证”。

---

### 6.3 低优先级与可维护性

| ID | 问题 | 证据 | 说明 |
|---|---|---|---|
| L1 | 算法注销与并发 run 存在 TOCTOU | `src/algorithm/algorithm_registry.c:164-195`：先 try_acquire/release guard，再检查 dependents 并 remove | 若另一个任务在 guard 释放后开始 run，注销仍会删除 ops；`algorithm_index_of()` 在并发注销下可能返回 count，随后 `g_algo_execution_guards[count]` 越界读。当前设计假定配置期只有一个控制任务。 |
| L2 | Scheduler `lateness` 用 `int32_t` 强转 | `src/core/scheduler.c:652-658` | 如果 tick 间隔超过 2^31 ms（约 24.8 天），差值会变成负数，任务长期不跑。建议文档化或使用 64 位有符号差值。 |
| L3 | `efw_debug_fast` 的 u64/i64 读取不完整 | `src/debug/efw_debug_fast.c:31-47,85-124,221-248` | `get_type_size` 支持 0x08/0x09，但 `read_point_value` 的 default 只读 4 字节；`value_equals` 却比较 8 字节，可能比较未初始化的 union 尾部。 |
| L4 | `efw_debug_runtime` 平均值乘法溢出、重复任务名 | `src/debug/efw_debug_runtime.c:189-194,79-95` | `avg*7` 在 avg 很大时 uint32 回绕；`register_task` 不查重名，`find_task` 总返回第一个。 |
| L5 | LiteTune 的 `lt_registry_validate_*` / `lt_registry_calc_*` 是死 API | `include/efw/debug/litetune/include/lt_registry.h:85-97,142-408` | `lt_init_validate_registries_()` 在 `lt_init.h:184-275` 重复实现了一套类似校验，且没有调用这些公开函数；规则可能逐渐分叉。 |
| L6 | LiteTune 命令重试可能重复执行 | `include/.../lt_cmd.h:146-155,236-372` | 命令回调先执行，响应入队成功后才写 response cache；如果 TX 队列满，向 host 返回 BUSY，host 用同一 frame id 重试会再次执行回调。对非幂等命令（校准、写入 Flash）有风险。 |
| L7 | 调试命令/快照使用本机字节序 `memcpy` | `src/debug/efw_debug_litetune.c:467-470,515-518`；`efw_debug_litetune_commands.inc:104-123` | LiteTune 其余部分显式小端；这些路径在 big-endian 目标上会与协议不一致。目标 MCU 通常小端，影响低。 |
| L8 | 测试覆盖缺口 | 见第 7 节 | 没有 COBS/RX/frame 测试、没有 GPIO 解析测试、没有 binary 误差方向测试、没有 debug state-machine 测试、没有裁剪配置构建测试。 |
| L9 | CMake 层开关不是独立的 | `CMakeLists.txt:115-141`（tools 无条件链接 devices/compute/logic/io） | `EFW_BUILD_TOOLS=ON` 且任一依赖层 OFF 时，CMake 配置阶段会引用不存在的 target；测试选项要求所有层 ON。 |
| L10 | `efw_motor_diff_cmd_t` 未被任何 API 使用 | `include/efw/device/actuator/motor.h:20-25` | 只有结构体定义，没有 bind/命令入口；且 `turn` 注释与 H4 相同，容易误导。 |
| L11 | `efw_debug_register_efw_hal` 把 enum 地址当 U32 读 | `src/debug/efw_debug.c:359-365` | `&ops->type` 是 `efw_hal_type_t*`；ARM 工具链若使用 short enum，`sizeof` 可能为 1，而监控点声明为 U32，会读到填充/相邻字段。 |
| L12 | App fault policy / trace callback 跨 epoch 保留 | `src/app/runtime.c:21-23,73-88`；`efw_init()` 未清理 | Module/Scheduler 的 fault policy 在初始化时清零，App 的不清；行为不一致，需确认是否有意。 |
| L13 | LiteTune 宏/构建开关组合不直观 | `CMakeLists.txt:120-139`；`tools.h:13-28`；`efw_debug_fast.c:16`；`efw_debug_runtime.c:9` | `EFW_ENABLE_DEBUG_BUILD`、`EFW_ENABLE_DEBUG`、`EFW_DEBUG_ENABLE`（基于 NDEBUG）、`EFW_ENABLE_DEBUG_FAST/ASYNC/RUNTIME` 四层开关；CMake Debug 构建会强制打开全部，Release 构建又可能把 fast/runtime 代码变成 stub。 |
| L14 | `efw_debug_litetune_init` 会自动接管 app/scheduler trace callback | `src/debug/efw_debug_litetune.c:265-270`；`src/debug/efw_debug.c:547-554` | 用户之前安装的 trace callback 会被静默覆盖；文档未提示。 |
| L15 | `efw_line_follower_bind_config` 不建立依赖边 | `src/device/sensor/line_tracking.c:225-283` | follower 不是注册表对象，无法阻止其引用的 sensor/pid/motor 被注销；update 会 fail closed，但依赖图不完整。 |

---

### 6.4 已核对、未发现明显缺陷的部分

以下部分逐行核对后未发现需要优先处理的问题：

- handle 编码/解析/tag/generation/epoch 的主体逻辑（`include/efw/core/handle.h`）。
- 生命周期合法转换与错误码门禁（`src/core/lifecycle.c`，与 `lifecycle.h` 矩阵一致）。
- Scheduler 正常路径：到期判断、单次执行、missed/overrun/deadline/fault policy、执行锁。
- Module 生命周期正常路径：依赖拓扑序、priority tie-break、Scheduler bridge、poll 与 lifecycle 互斥。
- Event 队列“启动时快照”语义、drop 计数、MPSC 临界区保护。
- SPSC channel 的 acquire/release 发布顺序、uint32 回绕、stats 饱和。
- Mailbox 的 sequence 回绕距离、覆盖计数、reader missed 统计。
- PID / ramp / low-pass / moving-average / encoder-speed / complementary 的有限值检查与状态提交顺序。
- 状态机核心：on_tick 后状态变化检测、转移优先级、进入失败回滚。
- 注册表模板的枚举互斥、末尾填洞、handle detach。
- CMake 测试列表：34 个测试源都在 `CMakeLists.txt` 中注册；没有发现“源文件存在但测试未注册”。
- `catalog/components.json` 与抽样的 `catalog/components/**/*.json` 完全一致；manifest 的 `efw_version` 与 components 一致。

---

## 7. 测试与构建覆盖评估

### 7.1 已注册的测试

CMake 中注册了 34 个测试可执行文件/场景，覆盖：

- 生命周期/边界/错误码：`efw_lifecycle_test`、`efw_boundary_test`、`efw_fault_policy_test`
- handle/注册表/容器：`efw_handle_test`、`efw_registry_contract_test`、`efw_container_contract_test`、`efw_pool_test`
- 依赖/设备/多 IO：`efw_dependency_test`、`efw_device_contract_test`、`efw_device_multi_io_test`、`efw_io_test`
- Module/App/Scheduler：`efw_module_state_handle_test`、`efw_module_execution_test`、`efw_module_workflow_test`、`efw_app_execution_test`、`efw_functional_app_test`、`efw_scheduler_long_soak_test`
- 事件/并发：`efw_event_long_soak_test`、`efw_spsc_channel_test`、`efw_mailbox_test`、`efw_mailbox_concurrency_test`、`efw_host_concurrency_test`
- 算法/逻辑/命令：`efw_algorithm_contract_test`、`efw_logic_test`、`efw_command_test`
- 异步 HAL/STM32：`efw_async_hal_test`、`efw_stm32_uart_adapter_test`
- fuzz/链接：`efw_fuzz_test`、`efw_full_link_test`、`efw_aggregate_smoke`
- 调试：`efw_debug_litetune_test`（仅 `EFW_ENABLE_DEBUG_BUILD=ON`）

### 7.2 未覆盖或无法覆盖的部分

| 缺口 | 证据/原因 |
|---|---|
| COBS 编解码、帧解析、RX 环形缓冲、discover/register 流程 | `tests/efw_debug_litetune_test.c` 只测试参数 staging/sync；没有调用 `lt_cobs_*`、`lt_parse_raw_frame`、`lt_rx_from_isr`。 |
| 二值循迹方向 | 测试只通过 line follower 覆盖加权模式，没有直接调用 `efw_line_tracking_error_binary`。 |
| GPIO 名字解析/时钟 | `efw_stm32_uart_adapter_test.c` 使用 fake HAL，但测试重点是 UART；没有 `efw_hal_gpio_init("PA99")` 之类的边界测试。 |
| 调试状态机 | API 为空壳，且 debug build 当前无法编译（H2）。 |
| 裁剪配置 | 没有 `EFW_ENABLE_COMM=0`、`ASYNC_IO=0`、`COMMAND=0`、`HAL_STM32=0` 的 CI 构建。H1/M1 因此长期潜伏。 |
| 调试构建 | 默认 `EFW_ENABLE_DEBUG_BUILD=OFF`；H2 不会被常规 CI 发现。 |
| MSVC 全量 | CMake 对 MSVC 有 `/W4 /WX`，但本环境未验证；部分 C11 atomics/`_Generic` 在 MSVC 上的支持需实机确认。 |

### 7.3 本次已执行/未执行的验证

**已执行（2026-11-17，MSVC 19.38 + CMake 4.4.4）：**

- 默认全功能 Debug 构建 + `ctest`：40/40 通过（构建参数含 `/utf-8 /experimental:c11atomics /wd4701 /wd4459 /wd4244 /wd4127`）。
- `EFW_ENABLE_COMM=0` 裁剪构建：失败，确认 H1（`io_registry.c:9/22` 的 C4013）。
- `EFW_ENABLE_DEBUG_BUILD=ON` 构建：失败，确认 H2，并发现 `efw_algo_ops_t` 旧字段访问、`g_sm_debug`、`strncpy/sscanf` 等额外错误。
- 生成了构建目录：`build/efw`、`build/efw-msvc-c11`、`build/efw-trim-comm0`、`build/efw-debug`。

**仍未执行/未验证：**

- 未用 GCC/Clang 复跑（本机无 GCC/Clang），因此 README 的 GCC 路径未实测。
- 未做 `git diff` 逐文件差异审阅。
- COBS 大帧越界、GPIO 名字解析、LiteTune RX 溢出竞争等仍是静态推导，未写针对性复现程序。
- 未验证 MSVC 下 `EFW_ENABLE_DEBUG_BUILD=ON` 修复后的行为（当前源码仍失败）。

因此 H1、H2 已是实测结论；M2/M3/M9 等属于静态分析，建议后续补最小复现。

---

## 8. 建议的修复顺序

### P0：先恢复可构建性与控制方向正确性

1. **H1**：修 CMake 的 HAL/COMM 裁剪，保证 README 推荐配置可编译。
2. **H2**：补/删 `g_sm_debug` 与 `debug_hash_string`，让 `EFW_ENABLE_DEBUG_BUILD=ON` 能编译。
3. **H3 + H4**：统一循迹与电机的 turn 符号契约；修文档 + 公式 + 测试。这是唯一可能让机器人“朝反方向跑”的问题。

### P1：运行时安全与协议健壮性

4. **M2**：COBS 解码边界用 32 位比较，补大帧 fuzz。
5. **M3**：GPIO 名字解析长度/范围/时钟。
6. **M9**：LiteTune RX 溢出状态改为单一所有者或临界区保护。
7. **M6**：拒绝同一 ops 指针多名称注册。
8. **M8**：区分参数错误与运行时 fault，避免误触发 reset/watchdog。
9. **M5**：LiteTune 初始化前检查 debug 是否就绪，或明确文档顺序。
10. **M4 / M11 / M12**：修文档/错误码/依赖幂等。

### P2：可维护性与覆盖

11. **M7 / M10 / L5 / L13**：清理调试宏、空壳 API、重复校验、开关层级。
12. **L1/L2/L3/L4/L6/L7**：并发/溢出/端序/幂等边界。
13. **L8**：补 COBS、二值循迹、GPIO、裁剪构建、调试构建测试。

---

## 9. 建议的阅读顺序（如果你要自己继续深入）

1. **先建立 handle/epoch 心智模型**  
   `include/efw/core/handle.h` → `src/internal/registry.h` → `src/internal/registry.c`

2. **再读生命周期与初始化**  
   `include/efw/core/lifecycle.h` → `src/core/lifecycle.c` → `src/core/init.c` → `src/core/dependency.c`

3. **然后读“谁在执行”**  
   `src/module/module_registry.c` → `src/core/scheduler.c` → `src/app/runtime.c`  
   重点看 Scheduler bridge、release_pending、execution guard、拓扑序。

4. **接着读数据面**  
   `src/core/event.c` → `src/core/channel.c` → `src/core/mailbox.c`

5. **再读硬件与设备**  
   `src/hal/hal_registry.c` → `src/hal/async.c` → `src/comm/comm_registry.c` → `src/io/io_registry.c` → `src/device/device_io.c` → `src/device/sensor_registry.c` → `src/device/actuator_registry.c`

6. **控制算法与逻辑**  
   `src/algorithm/algorithm_registry.c` → `src/algorithm/control/pid.c` → `src/device/sensor/line_tracking.c` → `src/logic/state_machine.c`

7. **最后读调试/协议**  
   `src/debug/efw_debug.c` → `src/debug/efw_debug_litetune.c` → `include/efw/debug/litetune/include/lt_config.h` → `lt_frame.h` → `lt_cobs.h` → `lt_rx.h` → `lt_init.h` → `lt_params.h` → `lt_cmd.h` → `lt_tx.h`

8. **构建与测试**  
   `CMakeLists.txt` → `src/efw_all.c` → `tests/efw_functional_app_test.c` → `tests/efw_boundary_test.c` → `tests/efw_host_concurrency_test.c`

---

## 10. 总结

EFW 的主体设计是清晰的：

- **静态注册表 + 名称/句柄双轨** 把配置期和运行期分开；
- **epoch + generation** 让“重新初始化后旧 handle 全部失效”成为可验证的硬约束；
- **生命周期矩阵 + execution guard** 把重入和错误时机变成明确错误码；
- **Module/Scheduler/App 三层执行模型** 让“业务只写 poll”成为可能；
- **设备多 IO + 依赖图** 把硬件绑定关系显式化；
- **LiteTune 两级参数写入** 在远程调参与运行安全之间做了合理折中。

当前最需要处理的是三类问题：

1. **构建裁剪路径不一致**（H1/M1）：README 推荐的宏裁剪在 CMake 下不成立，关 COMM/HAL 直接编译失败；
2. **调试构建从未被真正编译**（H2/M7/M10）：默认关闭导致 `g_sm_debug`、未使用静态函数、未声明全局变量等问题长期潜伏；
3. **控制方向契约不统一**（H3/H4）：加权/二值循迹和电机 turn 符号的文档与实现互相矛盾，`binary_mode` 下会实际反向。

除此之外，核心 handle/lifecycle/scheduler/event/mailbox/algorithm 的主体逻辑是自洽的，测试体系也覆盖了大量边界；把上述 P0/P1 修掉后，这套框架的可信度会明显提高。
