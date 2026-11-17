# EFW 核心重构 · 状态记录

日期：2026-11-14
分支：`refactor/efw-core-split`
范围：仅 `efw/` 库；`efw_studio/`、根 `examples/`、UI、tools 不在本轮范围。

## 一、结论

**库代码侧当前没有已知缺陷。** 剩余事项全部是验收签字、跨工具链验证和库外消费方迁移，不涉及本库实现。

需要区分三种把握程度：

| 层面 | 状态 | 依据 |
|---|---|---|
| 已证明 | 宿主 GCC 下功能与契约正确 | 40 项 CTest 全通过、`-Werror` 零告警、各层独立构建 |
| 已证明 | ARM Compiler 6.21（Keil armclang）编译 | Cortex-M3 / M4 全功能与裁剪配置均零告警通过（`-std=c11 -Wall -Wextra -Werror`） |
| 合理但未验证 | 真实硬件时序 | 尚无上板运行证据 |
| 已知限制 | Cortex-M0 / M0+ 不支持 | 无原生原子指令，`__atomic_*` 链接失败；已在 `config.h` 编译期报错拦截 |
| 已知未做 | 库外迁移、验收签字 | 属于范围外或人工 gate |

## 二、本轮完成的工作

### P2–P4 主体重构

- 分层 target：`efw_core` / `efw_io` / `efw_devices` / `efw_compute` / `efw_logic` / `efw_tools` / `efw_platform_host` / `efw_components`。
- handle 体系落地：`efw_handle_t` 为 `uint32_t`（tag + generation + index），配置期按名称取 handle，运行期只用 handle。
- 层基类首成员继承 + `offsetof == 0` 静态断言：`efw_io_base_t`、`efw_device_base_t`、`efw_compute_base_t`。
- 依赖建模统一到 `efw_dependency_*`，注册时校验并建立 HAL/COMM 依赖边。
- 零兼容：删除 legacy 符号与运行期 name API。

### P4 之后的质量修复（按提交顺序）

| commit | 内容 |
|---|---|
| `c26719b` | P3 收尾 |
| `e521b59` | P4 收尾（用户确认提交） |
| `e4dfee4` | 多 IO 基类扩展；删除最后 6 个 name 运行期 API；补生命周期操作矩阵；各层开启 `-Werror` |
| `ffa2fa1` | 新增 `efw/README.md` Quick Start |
| `09282d7` | 设计文档与执行计划入库 |
| `2dcd9f4` | 去掉 `--start-group`，改为依赖顺序链接 |
| `6fbeba2` | 公开 `efw_init` 声明，修复纯库模式对外不可用 |

具体修复点：

1. `efw_all.c` 补齐遗漏的 `internal/registry.c` 与 `hal/hal_adapter_stm32.c` 聚合入口。
2. `compute.reset` 从死字段变为可用：新增 `efw_algo_reset_handle`，并加 execution guard 与 run 互斥。
3. `efw_motor_write_handle` 增加 direction 合法性校验（仅 `-1/0/1`）。
4. 多 IO：`efw_device_base_t` 增加 `extra_io[]` / `extra_io_count`，注册期统一校验数量、非零与 tag，失败时回滚已建依赖边。
5. 两个 registry 补上 `internal/device_internal.h`（此前是隐式声明，隐式 int 返回值在 armcc 上行为不可预期）。
6. 生命周期契约写入 `include/efw/core/lifecycle.h`：状态机图、操作 × 状态矩阵、四类错误码判据。
7. `efw_init` 原只在 `src/internal/app_runtime.h` 声明，外部用户只包含公共头时无法调用（`-Werror` 下隐式声明失败），纯库模式实际不可用；声明移入 `include/efw/core/init.h` 并由 `efw/efw.h` 聚合。

## 三、验证证据

环境：WSL Ubuntu-22.04 + GCC，构建目录 `build/refactor-final`。

```
cmake -S efw -B build/refactor-final -DEFW_BUILD_EXAMPLES=ON
cmake --build build/refactor-final -j4
ctest --test-dir build/refactor-final --output-on-failure
```

| 检查项 | 结果 |
|---|---|
| 全量测试 | 40/40 通过 |
| 编译告警 | `-Wall -Wextra -Wpedantic -Werror` 下零告警（仅 gmake 时钟偏斜提示） |
| 各 layer target 独立构建 | 7/7 成功，`efw_core` 可最先单独构建 |
| `libefw_core.a` 定义组件符号 | 0 个（`efw_sensor_/actuator_/algo_/hal_/comm_/io_`） |
| `efw_all.c` 独立编译 | 通过，303 个全局符号 |
| 聚合链接 | 不再使用 `--start-group`，反序依赖链接通过 |

### 裁剪开关修复与补充

`EFW_ENABLE_SCHEDULER=0` 与 `EFW_ENABLE_MODULE=0` 此前无法通过 `-Werror`：`src/app/runtime.c` 中 `app_execution_enter` / `app_execution_leave` / `app_report_fault` 及其互斥状态只在 `#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER` 块内被引用，定义却在块外。已将定义移入同一条件块。

新增三个开关（默认 1，宿主门禁与 CMake 构建不变）：

- `EFW_ENABLE_COMMAND` → `core/command.c`
- `EFW_ENABLE_ASYNC_IO` → `core/mailbox.c` / `core/channel.c` / `hal/async.c`
- `EFW_ENABLE_HAL_STM32` → `hal/hal_adapter_stm32.c`（要求 `EFW_ENABLE_HAL=1`）

实测（armclang Cortex-M4，链接保留全部已编译代码）：全功能 68,752 B Code → 量产精简 46,878 B → 最小 10,322 B（ZI 2,580 B）。逐项开关收益见 `efw/README.md`。

## 四、未完成事项

| 事项 | 性质 | 说明 |
|---|---|---|
| §11 验收清单 8 项 | 人工 gate | 需逐项签字；其中"各层独立构建""core 无组件符号"两项证据已在上表 |
| workflow Step 2 / 26 / 43 回填 | 文档一致性 | 已执行但未勾选；Step 49 已勾而 §11 为空，两者矛盾 |
| Keil / armclang 实测 | 已完成 | Cortex-M3 / M4 编译零告警；Cortex-M0 已在 `config.h` 编译期拦截并给出原因 |
| `efw_studio/`、根 `examples/`、UI 迁移 | 范围外 | 仍使用旧 API；设计文档标注为 non-goal |

## 五、已定决策

| 决策 | 结论 | 理由 |
|---|---|---|
| 三套生命周期状态是否合并 | 不合并代码，只文档化 | 作用域与迁移方向不同，合并会丢失 app `STOPPED` 与 per-module 状态 |
| `EFW_MAX_DEVICE_EXTRA_IO` 默认值 | 保持 2 | 每台设备多占静态 RAM；编码器带 Z 相用 `-DEFW_MAX_DEVICE_EXTRA_IO=3` 覆盖 |
| `efw_platform_host` target | 保持独立 | 宿主仿真专用，合入 core 会污染固件 |

## 六、风险提示

- 测试全部为宿主单线程契约测试，**未覆盖真实硬件中断并发**；`efw_execution_guard` 的互斥语义只在单线程下验证过。
- 多 IO 只提供绑定与依赖建模，没有公开访问器告诉驱动"第 i 个 IO 对应 A/B/Z 相"，驱动需自行在 `ctx` 中保存语义。
- 仓库没有 `.gitattributes`，Git 持续提示 LF→CRLF 转换，不影响功能但会增加跨平台 diff 噪音。
  - 2026-11-17：已加入 `.gitattributes` 并清理 CRLF-only 噪音。
