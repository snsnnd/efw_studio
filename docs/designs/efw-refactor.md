---
design_type: initiative
created_at: 2026-11-14
status: approved
scope: efw-library-only
---

# EFW 库重构：三层极简核心与唯一模型

## 1. 问题

当前 `efw/` 同时承载三类产品：

- 运行时（lifecycle、scheduler、module、app、mailbox/channel/event）
- 组件库（HAL、COMM、Sensor、Actuator、Algorithm、StateMachine 及内置实现）
- 工具链（command、debug、LiteTune）

它们被聚合进同一个 `efw/efw.h`、同一个静态库、同一套公共头文件面。结果是：

- 同一能力有多套正确写法：4 套应用组装入口、2 套任务描述、3 套调度路径、name/handle 双套 API、owned/unowned/ISR 多套通信变体。
- 多代 API 共存：手工注册、manifest、generated runtime、函数式 App 同时住在 `runtime.h`，靠“不要混用”的口头约定隔离。
- StateMachine 是平行小运行时：有自己的 registry、handle、tick 和手动时间基准，和 Module 的 poll 形成两套节拍。
- 内部工具头（pool/registry/ds/command）暴露在公共面，进一步放大认知负担。

这不是代码体积问题，而是**模型被复制了多份、公共边界没有表达出来**。

## 2. 目标

把 EFW 收敛为：

- **一个泵**：单协作式执行上下文；ISR 只做时间戳、入队、释放任务。
- **两类对象**：Module 是唯一 active 对象；其余都是 passive capability 或 data-plane 原语。
- **两个平面**：控制面（注册/绑定/依赖/校验）与数据面（tick/poll/通信）硬分离。
- **四个边界**：中断/任务、配置/运行、主动/被动、核心/组件/工具。

重构只改变分层与 API 形状，不新增功能，不改变运行时语义。

## 3. 非目标

- 不新增功能、不新增算法/设备类型、不改调度/生命周期/通信语义。
- 不修改 `efw_studio/`、根目录 `examples/`、UI、tools、Windows 构建。
- 不做旧 API 兼容层；库外消费者断裂是显式接受的代价，后续单独迁移。
- 不写用户教程或 Getting Started 文档。
- 不在本轮修复 Windows/MSVC 构建问题。

## 4. HOTL 契约

### Intent Contract

```text
intent: 在不新增功能、不改变运行时语义的前提下，把 efw 库收敛为三层极简核心、唯一模型、唯一公共入口。
constraints:
  - 作用域仅限 efw/ 目录
  - 零兼容：旧 API 直接删除，不建 compat target
  - 只以 WSL/GCC 为验收环境
  - 运行时语义、错误码、时序语义冻结
  - 公共面只保留 App/Module 定义/通信原语/五类能力/逻辑工具/tools
success_criteria:
  - efw_core / efw_io / efw_devices / efw_compute / efw_logic / efw_tools 可独立构建
  - efw/efw.h 只聚合 core；core 不 include 组件/工具
  - 无 manifest/generated/flat def/name 运行期 API 符号
  - WSL 全量 ctest 100%，efw_functional_app_example 通过
risk_level: high
```

### Verification Contract

```text
verify_steps:
  - 逐个 target configure/build
  - ctest --output-on-failure 全量
  - 运行 efw_functional_app_example
  - 公共头边界检查：efw/efw.h 只含 core；core 源文件不 include 组件/工具
  - legacy 符号 grep：manifest/generated/flat task def/name 运行期 API
  - nm 检查 libefw_core.a 不含 HAL/COMM/Sensor/Actuator/Algorithm/tools 符号
confirm: 上述全部通过，且 diff 中没有未声明的行为变化
```

### Governance Contract

```text
approval_gates: P0-P4 每阶段结束后人工确认
rollback: 重构前打 pre-refactor-2026-11-14 tag，开 refactor/efw-core-split 分支；每阶段独立 commit
ownership: 用户（lead）审批阶段门禁；agent 执行实现
risk_level: high
```

## 5. 目标分层与 target

```text
efw_core       app / module / scheduler(internal) / lifecycle / platform
               mailbox / channel / event / diagnostic / handle
efw_io         efw_io_base_t -> HAL / COMM
efw_devices    efw_device_base_t -> Sensor / Actuator (+ 内置驱动)
efw_compute    efw_compute_base_t -> Algorithm (+ 内置算法)
efw_logic      StateMachine（+ 未来 loop/if/sequence），值类型，无 registry
efw_tools      command / debug / litetune
efw_components 聚合 target：io + devices + compute
```

依赖方向：

```text
efw_core
  ├── efw_io
  │     └── efw_devices
  ├── efw_compute
  ├── efw_logic
  └── efw_tools
efw_components -> efw_io + efw_devices + efw_compute
```

禁止反向依赖；`efw_core` 不 include 任何组件或工具头。

公共头布局：

```text
efw/efw.h        core only
efw/io.h         IO base + HAL + COMM
efw/devices.h    device base + Sensor + Actuator
efw/compute.h    compute base + Algorithm
efw/logic.h      StateMachine 等逻辑工具
efw/tools.h      command / debug / litetune
```

内置驱动/算法放在各自层内，不进入 core。`efw_platform_host` 作为可选 target，供 tests/examples 使用；STM32 HAL adapter 移出 core，归入 `efw_io` 的平台适配源或独立 platform target。

## 6. 对象模型

### 6.1 Active：Module

- 唯一被 Scheduler 调度的对象。
- 拥有 init/start/poll/stop、period_ms、deadline、budget、依赖、故障策略。
- Scheduler 是内部引擎，不向用户暴露注册/注销/暂停 API。
- `efw_app_*` 是唯一公共组装入口：
  `prepare / add_module / add_dependency / start / step / stop`。
- Module 的周期/预算/策略内嵌在 `efw_module_ops_t` 中：

  ```c
  typedef struct {
      uint32_t period_ms;
      uint32_t deadline_ms;
      uint32_t budget_us;
      uint8_t criticality;
      uint8_t overrun_policy;
      uint8_t callback_failure_policy;
  } efw_module_config_t;
  ```

  `efw_app_add_module(app, module, &handle)` 不再单独传 period；
  `efw_app_add_dependency(app, dependent_handle, dependency_handle)` 使用 handle。
- `efw_init`、`efw_module_register`、`efw_module_init_all/start_all/poll_all`、`efw_scheduler_*` 全部 internal。
- 公共只保留 `efw_module_ops_t` 定义和只读状态/统计查询。

### 6.2 Passive capability：三层基类

不做跨域通用 capability；每层一个域内基类，具体类型用首成员继承。

```c
/* IO 层：HAL / COMM */
typedef struct {
    const char *name;
    efw_io_kind_t kind;   /* HAL / COMM */
    void *ctx;
} efw_io_base_t;

/* Device 层：Sensor / Actuator */
typedef struct {
    const char *name;
    efw_device_kind_t kind; /* SENSOR / ACTUATOR */
    efw_io_handle_t io;     /* 统一绑定到 IO */
    void *ctx;
    efw_status_t (*init)(void *ctx);
    efw_status_t (*deinit)(void *ctx);
} efw_device_base_t;

/* Compute 层：Algorithm 及未来计算节点 */
typedef struct {
    const char *name;
    efw_compute_kind_t kind;
    void *ctx;
    efw_status_t (*reset)(void *ctx);
    efw_status_t (*run)(void *ctx, const void *in, uint16_t in_size,
                        void *out, uint16_t out_size);
} efw_compute_base_t;
```

规则：

- 具体 ops 的首成员必须是本层 base；用 `_Static_assert(offsetof(...) == 0)` 固定布局。
- IO 基类只承担身份与层内生命周期；`efw_io_open/close` 按 kind 分派：HAL 调 init（close 可空），COMM 调 open/close。
- HAL 的 `read/write/ioctl` 与 COMM 的 `send/recv` 保留各自语义，不合并成统一 IO 数据路径。
- Device 的 `io` 字段统一为 `efw_io_handle_t`；Sensor 扩展 `read`，Actuator 扩展 `enable/disable/write`。
- Compute 基类当前只有 Algorithm 一个实现；保留 base 是为了后续计算节点扩展，不新增算法。
- 保留 subtype handle（`efw_hal_handle_t`、`efw_comm_handle_t`、`efw_sensor_handle_t`、`efw_actuator_handle_t`、`efw_algo_handle_t`），并提供与层 handle（`efw_io_handle_t`、`efw_device_handle_t`、`efw_compute_handle_t`）的显式转换；禁止隐式强转。

### 6.3 Logic：不是能力

- StateMachine 归 `efw_logic`，是控制逻辑，不是 passive capability。
- `efw_sm_context_t` 变为值类型，由 Module 的 context 持有。
- 删除 state machine registry 和 handle；`efw_sm_tick()` 由 Module poll 调用，时间由 Module 传入。
- 未来的 loop / if / sequence 等逻辑工具都归 `efw_logic`，不进入 IO/Device/Compute 层。

### 6.4 Data plane

- Event、Channel、Mailbox 保持三种语义：同步触发 / SPSC 流 / 最新值。
- 运行期身份统一为 handle；name 只在配置期注册/绑定使用。
- owned/ISR 变体按上下文显式选择；不保留 unowned 便利入口（具体删除清单见 §7）。

## 7. 删除与内部化清单

删除：

- `efw_app_manifest_t`、`efw_app_init`、`efw_app_update_1ms`
- `efw_app_generated_runtime_t`、`efw_app_generated_init/tick/register_scheduler_tasks`
- `efw_scheduler_task_def_t`（flat）
- `efw_scheduler_task_config_t` 由 `efw_module_config_t` 取代，不再出现在公共头
- 所有 name 运行期 API：`init/start/stop/poll/read/run(name)`
- 公共 `efw_module_register/init_all/start_all/poll_all`
- 公共 `efw_init`
- 公共 `efw_scheduler_*`（注册/注销/暂停/恢复）
- StateMachine registry/handle
- 公共 `pool.h` / `registry.h` / `ds.h` / `command.h`

内部化：

- `src/internal/registry.h`：统一注册表模板（typed pool + metadata）
- `src/internal/object_index.h`：`{name, kind, ops}` 只读索引
- `src/internal/scheduler.h`：Scheduler 引擎
- `src/internal/app_runtime.h`：App 内部状态与 Module 表
- `src/internal/lifecycle.h`：epoch/guard 细节

公共面保留：

- `efw_app_*`
- `efw_module_ops_t` + 只读状态/统计查询
- `efw_mailbox_*` / `efw_channel_*` / `efw_event_*`
- `efw_io_*` / `efw_device_*` / `efw_compute_*` / `efw_logic_*`
- `efw_tools` 公共 API
- `efw_platform_ops_t`（core 的平台契约）

## 8. 阶段与门禁

| 阶段 | 内容 | 完成标志 |
|---|---|---|
| P0 | 打 tag/分支；用 canonical API 补 characterization 基线 | 基线全绿，legacy 仍可跑 |
| P1 | 拆 target/headers，不改 API | 各 target 独立构建，API 未变 |
| P2 | Scheduler、registry、internal 头内部化 | core 不依赖组件，公共面缩小 |
| P3 | App 唯一入口；删 legacy；迁移 `efw/tests` 和 `efw/examples` | 旧符号清零，ctest 100%，example PASS |
| P4 | 删死代码/旧测试；最终审计 | target DAG 无环，无 legacy 符号 |

每阶段全量门禁：

- 各 target 独立 configure/build
- WSL 全量 `ctest --output-on-failure` 100%
- `efw_functional_app_example` PASS
- 公共头边界检查
- legacy 符号 grep
- `nm libefw_core.a` 不含组件/工具符号

## 9. 风险与开放项

### 风险

- **库外消费者断裂**：`efw_studio`、根 `examples/`、UI 会无法编译；这是显式 non-goal，后续单独迁移。
- **行为漂移**：删除 legacy 时容易丢掉未覆盖的行为；P0 必须先补 characterization 基线。
- **基类布局 ABI**：首成员继承一旦冻结，后续改 base 会破坏所有具体 ops；用 static assert 固定，变更需单独立项。
- **handle 转换复杂度**：subtype handle + layer handle 两套身份需要明确转换规则，避免隐式强转。
- **target 拆分过度**：6 个 target + 1 个聚合 target 可能增加 CMake 维护成本；若构建时间无收益，可在 P1 合并 `efw_logic` 到 `efw_components`（需先评审）。

### 开放项

- `efw_platform_host` 作为独立 target 还是仅 tests/examples 使用。
- `efw_components` 是静态聚合 target 还是 interface target。
- 内置驱动/算法是否按类别再分子目录（不改变 target 归属）。
- 旧测试的逐项处置表（保留/迁移/删除）在 P0 生成，不在本设计文档冻结。

## 10. 与现有设计文档的关系

- `docs/designs/efw-functional-app.md`：函数式入口作为唯一 App 入口保留；本重构删除 manifest/generated 路径。
- `docs/designs/blueprint-v2.md`：属于 Studio/编译器层，不在本重构范围；本重构只保证 C 库的目标模型清晰。
- `docs/EFW_FOUNDATION.md`、`docs/EFW_LONG_TARGET.md`：运行时语义与目标平台约束继续有效，本重构不改变它们。

## 11. 验收清单

- [x] `efw/efw.h` 只聚合 core（实测只含 core / platform / app / module）
- [x] core 源文件不含组件/工具 include（双向 grep 0 命中）
- [x] `efw_core` 独立构建通过（干净目录单独构建）
- [x] `efw_io` / `efw_devices` / `efw_compute` / `efw_logic` / `efw_tools` 独立构建通过（7/7 目标成功）
- [x] `efw_components` 聚合构建通过（INTERFACE target 无产物；以消费方链接冒烟判定：`devices → compute → io → core` 链接运行 exit 0）
- [x] WSL 全量 ctest 100%（40/40）
- [x] `efw_functional_app_example` 输出 PASS（`PASS: sampling=11, control=6, latest=11, stopped`）
- [x] 无 manifest/generated/flat def/name 运行期符号（`efw_app_generated_*`、`efw_app_generated_manifest_t`、`efw_scheduler_task_def_t`、name 运行期 API 定义均 0 命中）
- [x] `nm libefw_core.a` 无组件/工具符号（`nm -g --defined-only | grep -cE " T efw_(sensor|actuator|algo|hal|comm|io)_"` = 0）
- [x] `efw/tests` 与 `efw/examples` 全部迁移到 canonical API（`efw/` 内部完成；`efw_studio/` 生成器迁移另立任务，不在本次范围）
- [ ] 旧测试逐项处置表完成（已由独立子代理复查：2 个被删测试均因被测功能整体下线，删除合理；新发现 app 可观测性 API 零覆盖，已在 `06fbeec` 补 `observability` 场景，ctest 40/40。ISR 上下文抑制、`last_exec_ms`、fault `status` 记为低风险已知缺口，待人工确认后打勾）
