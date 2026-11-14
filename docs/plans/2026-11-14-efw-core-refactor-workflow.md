---
intent: 在不新增功能、不改变运行时语义的前提下，把 efw 库收敛为三层极简核心、唯一模型、唯一公共入口。
success_criteria:
  - efw_core / efw_io / efw_devices / efw_compute / efw_logic / efw_tools 可独立构建
  - efw/efw.h 只聚合 core，core 不 include 组件/工具
  - 无 manifest/generated/flat task def/name 运行期符号
  - WSL 全量 ctest 100%，efw_functional_app_example 通过
risk_level: high
auto_approve: false
branch: refactor/efw-core-split
worktree: false
---

# EFW 库重构 Workflow

设计文档：`docs/designs/efw-refactor.md`
作用域：仅 `efw/`。`efw_studio/`、根 `examples/`、UI、tools、Windows 构建全部不做。
验收环境：WSL Ubuntu-22.04 / GCC。

## Test Disposition

| 测试文件 | 处置 | 归属 |
|---|---|---|
| efw_app_runtime_test.c | 删除 | manifest 路径移除 |
| efw_generated_runtime_test.c | 删除 | generated 路径移除 |
| efw_functional_app_test.c | 保留并补基线 | efw_core |
| efw_app_execution_test.c | 保留/迁移 | efw_core |
| efw_module_execution_test.c | 保留 | efw_core |
| efw_module_state_handle_test.c | 保留 | efw_core |
| efw_module_workflow_test.c | 保留/迁移 | efw_core |
| efw_scheduler_long_soak_test.c | 保留/迁移到 internal scheduler | efw_core |
| efw_smoke_test.c | 保留/迁移 | efw_core |
| efw_lifecycle_test.c | 保留 | efw_core |
| efw_dependency_test.c | 保留 | efw_core |
| efw_mailbox_test.c | 保留 | efw_core |
| efw_mailbox_concurrency_test.c | 保留 | efw_core |
| efw_spsc_channel_test.c | 保留 | efw_core |
| efw_event_long_soak_test.c | 保留 | efw_core |
| efw_execution_guard_test.c | 保留 | efw_core |
| efw_handle_test.c | 保留 | efw_core |
| efw_pool_test.c | 保留/内部化 | efw_core |
| efw_registry_contract_test.c | 保留/内部化 | efw_core |
| efw_container_contract_test.c | 保留/内部化 | efw_core |
| efw_boundary_test.c | 保留 | 跨层 |
| efw_fuzz_test.c | 保留 | efw_core |
| efw_fault_policy_test.c | 保留 | efw_core |
| efw_full_link_test.c | 保留/迁移 | efw_components + efw_tools |
| efw_platform_test.c | 保留 | efw_platform_host |
| efw_host_concurrency_test.c | 保留 | efw_platform_host |
| efw_async_hal_test.c | 保留 | efw_io |
| efw_stm32_uart_adapter_test.c | 保留 | efw_io |
| efw_command_test.c | 保留 | efw_tools |
| efw_debug_litetune_test.c | 保留 | efw_tools |
| efw_device_contract_test.c | 保留/迁移 | efw_devices |
| efw_algorithm_contract_test.c | 保留/迁移 | efw_compute |
| efw_io_test.c | 新增 | efw_io |
| efw_logic_test.c | 新增 | efw_logic |

补充（P3 实际落地）：StateMachine 降为值类型后，`efw_registry_contract_test.c` 中的 registry 段已删除；新增的 `efw_logic_test.c` 覆盖 init/tick/transition/timeout(on_enter 失败回滚)/trace/lifecycle；`efw_io_test.c` 覆盖 `efw_io_open/close` 的 tag 分派与 handle 转换。原计划的 `efw_state_machine_test.c` 与实际文件名 `efw_logic_test.c` 等价。

## P0 基线

- [x] **Step 1: 记录当前基线**
action: 在 WSL 中配置/构建/运行当前 `efw` 全量测试，把输出保存到 `build/refactor-baseline.log`。确认 37/37 通过、`efw_functional_app_example` 输出 PASS。不要改源码。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake -S efw -B build/refactor-baseline -DEFW_BUILD_EXAMPLES=ON > /tmp/efw-baseline-cfg.log 2>&1 && cmake --build build/refactor-baseline -j4 > /tmp/efw-baseline-build.log 2>&1 && ctest --test-dir build/refactor-baseline --output-on-failure | tee build/refactor-baseline.log | tail -5"

- [ ] **Step 2: 建分支与基线 tag**
action: 让用户先处理当前未提交改动（commit 或 stash）。然后创建 tag `pre-refactor-2026-11-14` 和分支 `refactor/efw-core-split`。只做 git 操作，不改文件。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && git rev-parse pre-refactor-2026-11-14 && git rev-parse --abbrev-ref HEAD"
gate: human

- [x] **Step 3: 确认测试处置表**
action: 让用户确认本文件顶部的 Test Disposition 表；如有改动，只修改该表，不动源码。
loop: false
max_iterations: 1
verify:
  type: human-review
  check: Test Disposition 表与设计文档 §7/§8 一致，用户确认无遗漏
gate: human

- [x] **Step 4: 补 App characterization 基线**
action: 检查 `efw/tests/efw_functional_app_test.c` 和 `efw/tests/efw_app_execution_test.c`，用 `rg -n "TEST|CHECK"` 列出已有用例。补以下缺失用例：重复 prepare 返回 BUSY；start 后 add_module 返回 FROZEN；环依赖返回错误；start 失败清理已启动模块；stop 失败可重试；stop 后 step 返回 INVALID_STATE。只加测试，不改运行时代码。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor-baseline -j4 && ctest --test-dir build/refactor-baseline -R 'functional_app|app_execution' --output-on-failure"

- [x] **Step 5: 补 scheduler characterization 基线**
action: 检查 `efw/tests/efw_scheduler_long_soak_test.c` 和 `efw/tests/efw_smoke_test.c`。补以下缺失用例：绝对时间推进、不补跑历史周期、period/deadline/budget 统计、overrun/callback failure 策略、pause/resume 语义。只加测试，不改运行时代码。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor-baseline -j4 && ctest --test-dir build/refactor-baseline -R 'scheduler|smoke' --output-on-failure"

- [x] **Step 6: 补通信 characterization 基线**
action: 检查 `efw/tests/efw_mailbox_test.c`、`efw/tests/efw_mailbox_concurrency_test.c`、`efw/tests/efw_spsc_channel_test.c`、`efw/tests/efw_event_long_soak_test.c`。补以下缺失用例：Mailbox 最新值覆盖/sequence/missed_updates；SPSC 满/空边界；Event 队列满/同步触发；ISR 发布路径。只加测试，不改运行时代码。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor-baseline -j4 && ctest --test-dir build/refactor-baseline -R 'mailbox|spsc|event' --output-on-failure"

- [x] **Step 7: 补 Module/ownership characterization 基线**
action: 检查 `efw/tests/efw_module_execution_test.c`、`efw/tests/efw_module_state_handle_test.c`、`efw/tests/efw_module_workflow_test.c`、`efw/tests/efw_execution_guard_test.c`。补以下缺失用例：init/start/poll/stop 顺序；依赖未就绪跳过；bridge 独占 poll；epoch 失效；重入返回 BUSY；单活动 App 所有权。只加测试，不改运行时代码。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor-baseline -j4 && ctest --test-dir build/refactor-baseline -R 'module|execution_guard' --output-on-failure"

- [x] **Step 8: P0 全量门禁**
action: 在当前源码上跑完整基线。确认 100% 通过，记录 commit 和测试数量；不进入 P1，直到用户确认。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor-baseline -j4 && ctest --test-dir build/refactor-baseline --output-on-failure"
gate: human

## P1 Target 与头文件拆分

- [x] **Step 9: 建立 efw_core target**
action: 修改 `efw/CMakeLists.txt`：新增选项 `EFW_BUILD_CORE`、`EFW_BUILD_IO`、`EFW_BUILD_DEVICES`、`EFW_BUILD_COMPUTE`、`EFW_BUILD_LOGIC`、`EFW_BUILD_TOOLS`、`EFW_BUILD_COMPONENTS`、`EFW_BUILD_PLATFORM_HOST`；新增 `efw_core` STATIC target，源文件为 `src/core/*`（排除 `src/core/command.c`）、`src/app/runtime.c`、`src/module/module_registry.c`、`src/platform/platform.c`。不要移动源文件，只改 CMake 分组。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake -S efw -B build/refactor -DEFW_BUILD_CORE=ON -DEFW_BUILD_TESTS=ON -DEFW_BUILD_EXAMPLES=ON && cmake --build build/refactor --target efw_core -j4"

- [x] **Step 10: 建立 efw_io target**
action: 在 `efw/CMakeLists.txt` 新增 `efw_io` STATIC target，源文件为 `src/hal/hal_registry.c`、`src/hal/hal_adapter_stm32.c`、`src/hal/async.c`、`src/comm/comm_registry.c`；链接 `efw_core`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_io -j4"

- [x] **Step 11: 建立 efw_devices target**
action: 在 `efw/CMakeLists.txt` 新增 `efw_devices` STATIC target，源文件为 `src/device/*.c` 和 `src/device/sensor/*.c`、`src/device/actuator/*.c`；链接 `efw_core` 和 `efw_io`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_devices -j4"

- [x] **Step 12: 建立 efw_compute target**
action: 在 `efw/CMakeLists.txt` 新增 `efw_compute` STATIC target，源文件为 `src/algorithm/*.c` 和 `src/algorithm/**/*.c`；链接 `efw_core`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_compute -j4"

- [x] **Step 13: 建立 efw_logic target**
action: 在 `efw/CMakeLists.txt` 新增 `efw_logic` STATIC target，源文件为 `src/state/state_machine_registry.c`；链接 `efw_core`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_logic -j4"

- [x] **Step 14: 建立 efw_tools target**
action: 在 `efw/CMakeLists.txt` 新增 `efw_tools` STATIC target，源文件为 `src/core/command.c` 和 `src/debug/*.c`；链接 `efw_core`、`efw_io`、`efw_devices`、`efw_compute`、`efw_logic`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_tools -j4"

- [x] **Step 15: 建立 efw_platform_host target**
action: 在 `efw/CMakeLists.txt` 新增 `efw_platform_host` STATIC target，源文件为 `src/platform/host.c`；链接 `efw_core`。从 `efw_core` 源列表中移除 `src/platform/host.c`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_platform_host -j4"

- [x] **Step 16: 添加聚合公共头**
action: 新建 `efw/include/efw/io.h`、`efw/include/efw/devices.h`、`efw/include/efw/compute.h`、`efw/include/efw/logic.h`、`efw/include/efw/tools.h`，各自聚合本层头文件。把 `efw/include/efw/efw.h` 裁剪为只包含 core 头：common/config/diagnostic/dependency/handle/channel/execution_guard/mailbox/lifecycle/registry/pool/ds/platform/app/module/event。不要改变各头文件内容。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 17: 建立 efw_components 聚合 target**
action: 在 `efw/CMakeLists.txt` 新增 `efw_components` INTERFACE target，链接 `efw_io`、`efw_devices`、`efw_compute`。让 `efw_full_link_test` 链接 `efw_components` + `efw_logic` + `efw_tools`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R full_link --output-on-failure"

- [x] **Step 18: P1 全量门禁**
action: 逐个 target 构建并跑全量测试。确认 API 未变、所有测试通过；不进入 P2，直到用户确认。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && for t in efw_core efw_io efw_devices efw_compute efw_logic efw_tools efw_platform_host; do cmake --build build/refactor --target \$t -j4 || exit 1; done && ctest --test-dir build/refactor --output-on-failure"
gate: human

## P2 内部化 Scheduler 与 Registry

- [x] **Step 19: 引入 efw_module_config_t 与 handle 化 App API**
action: 修改 `efw/include/efw/module/module.h`：新增 `efw_module_config_t`（period_ms/deadline_ms/budget_us/criticality/overrun_policy/callback_failure_policy）；把 criticality/overrun/callback failure 枚举从 scheduler.h 移到 module.h，命名为 `efw_module_criticality_t`、`efw_module_overrun_policy_t`、`efw_module_callback_failure_policy_t`；`efw_module_ops_t` 用 `efw_module_config_t config` 取代 `const efw_scheduler_task_config_t *schedule`。修改 `efw/include/efw/app/runtime.h`：`efw_app_add_module(app, module, efw_module_handle_t *out_handle)`；`efw_app_add_dependency(app, dependent_handle, dependency_handle)`；在 `efw_app_t` 增加 `efw_module_handle_t handles[EFW_MAX_MODULES]`。修改 `efw/src/app/runtime.c` 和 `efw/src/module/module_registry.c`，改用 `module->config.period_ms` 和 handle 表。同步修改 `efw/examples/functional_app.c`、`efw/tests/efw_functional_app_test.c`、`efw/tests/efw_app_execution_test.c`、`efw/tests/efw_module_workflow_test.c`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'functional_app|app_execution|module_workflow' --output-on-failure"

- [x] **Step 20: Scheduler 声明内部化**
action: 新建 `efw/src/internal/scheduler.h`，把 `efw/include/efw/core/scheduler.h` 中的调度引擎声明移入；`module_registry.c`、`runtime.c` 改为 include 内部头。删除 `efw/include/efw/core/scheduler.h`，确保 `efw/include/efw/efw.h` 不再聚合 scheduler。把直接使用 scheduler 的测试改为 include `src/internal/scheduler.h`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R '#include \"efw/core/scheduler.h\"' efw/include && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 21: efw_init 与 Module 变更 API 内部化**
action: 新建 `efw/src/internal/app_runtime.h` 和 `efw/src/internal/module_registry.h`，把 `efw_init`、`efw_module_register`、`efw_module_unregister`、`efw_module_init_all/start_all/poll_all/stop_all`、`efw_module_add_dependency/remove_dependency`、`efw_module_register_scheduler_task*` 的声明移入。公共 `efw/include/efw/module/module.h` 只保留 `efw_module_ops_t`、`efw_module_handle_t`、`efw_module_get_state_handle`、`efw_module_get_by_handle`、`efw_module_count`、`efw_module_enumerate`、`efw_module_count_by_type`。更新所有内部 include 和测试。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 22: 内部 registry 模板 + efw_io 重构**
action: 新建 `efw/src/internal/registry.h`，提供 `{name, kind, ops}` metadata + typed pool 的通用注册/查找/枚举 helper。把 `src/hal/hal_registry.c` 和 `src/comm/comm_registry.c` 改为使用该模板；保持公共 API 行为不变。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'async_hal|stm32_uart|boundary' --output-on-failure"

- [x] **Step 23: efw_devices registry 重构**
action: 把 `src/device/sensor_registry.c`、`src/device/actuator_registry.c` 改为使用 `src/internal/registry.h`；保持 sensor/actuator 公共 API 行为不变。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'device_contract' --output-on-failure"

- [x] **Step 24: efw_compute registry 重构**
action: 把 `src/algorithm/algorithm_registry.c` 改为使用 `src/internal/registry.h`；保持 algorithm 公共 API 行为不变。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'algorithm_contract' --output-on-failure"

- [x] **Step 25: 内部头移出公共 include**
action: 把 `efw/include/efw/core/pool.h`、`registry.h`、`ds.h`、`command.h` 移动到 `efw/src/internal/`（或 tools），更新所有 include 路径。公共 `efw/efw.h` 不再包含它们。保留 `handle.h` 的公共类型定义。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw/core/\(pool\|registry\|ds\|command\)\.h' efw/include/efw/efw.h && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [ ] **Step 26: P2 全量门禁**
action: 确认公共面已缩小、core 不依赖组件、全量测试通过。不进入 P3，直到用户确认。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && for t in efw_core efw_io efw_devices efw_compute efw_logic efw_tools; do cmake --build build/refactor --target \$t -j4 || exit 1; done && ctest --test-dir build/refactor --output-on-failure"
gate: human

## P3 App 唯一入口与删除 Legacy

- [x] **Step 27: 删除 manifest 入口**
action: 从 `efw/include/efw/app/runtime.h` 和 `efw/src/app/runtime.c` 删除 `efw_app_manifest_t`、`efw_app_init`、`efw_app_update_1ms` 及对应实现；删除 `efw/tests/efw_app_runtime_test.c`；更新所有引用。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_app_manifest_t\|efw_app_init(\|efw_app_update_1ms' efw/include efw/src efw/tests && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 28: 删除 generated 入口**
action: 从 `efw/include/efw/app/runtime.h` 和 `efw/src/app/runtime.c` 删除 `efw_app_generated_runtime_t`、`efw_app_generated_init/tick/register_scheduler_tasks` 及对应实现；删除 `efw/tests/efw_generated_runtime_test.c`；更新所有引用。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_app_generated' efw/include efw/src efw/tests && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 29: 删除 flat task def**
action: 从内部 scheduler 删除 `efw_scheduler_task_def_t`、`descriptor_from_legacy`、`legacy_from_descriptor` 及兼容路径；把所有测试改用 canonical descriptor 或 App API。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_scheduler_task_def_t' efw/include efw/src efw/tests && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 30: 删除 Module name 运行期 API**
action: 从 `efw/include/efw/module/module.h` 和 `efw/src/module/module_registry.c` 删除 `efw_module_get`、`efw_module_get_state`、`efw_module_unregister`、`efw_module_init/start/stop/poll`（含 name 版本）。保留 handle 版本和只读查询。更新测试中的 name 调用。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_module_\(get\|get_state\|unregister\|init\|start\|stop\|poll\)(' efw/include/efw/module && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 31: 删除 HAL/COMM name 运行期 API**
action: 从 `efw/include/efw/hal/hal.h`、`efw/include/efw/comm/comm.h` 及对应源文件删除 name 版 `get/read/write/ioctl/send/recv/open/close/unregister`；保留 handle 版本和配置期 `get_handle`。更新测试。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_\(hal\|comm\)_\(get\|read\|write\|ioctl\|send\|recv\|open\|close\|unregister\)(' efw/include/efw/hal efw/include/efw/comm && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 32: 删除 Sensor/Actuator/Algorithm name 运行期 API**
action: 从 `sensor.h`、`actuator.h`、`algorithm/registry.h` 及对应源文件删除 name 版 `get/read/write/enable/disable/run/init_device/bind_hal/bind_comm/unregister`；保留 handle 版本和配置期 `get_handle`。更新测试。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_\(sensor\|actuator\|algo\)_\(get\|read\|write\|enable\|disable\|run\|init_device\|bind_hal\|bind_comm\|unregister\)(' efw/include/efw/device efw/include/efw/algorithm && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 33: StateMachine 降为逻辑值类型**
action: 修改 `efw/include/efw/state/state_machine.h` 与 `efw/src/state/state_machine_registry.c`：删除 `efw_sm_handle_t`、registry、`efw_sm_register/unregister/get/enumerate/count`；`efw_sm_context_t` 由调用方持有，`efw_sm_init/tick/transition_to/set_transitions/current_state` 只操作 context。文件移动到 `efw/include/efw/logic.h` 与 `efw/src/logic/state_machine.c`，更新 `efw_logic` 的 CMake 源列表。新增 `efw/tests/efw_logic_test.c` 并加入 CMake，覆盖值类型用法。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_sm_handle_t\|efw_sm_register\|efw_sm_get(' efw/include efw/src && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'logic|boundary|smoke' --output-on-failure"

- [x] **Step 34: IO 基类头**
action: 新建 `efw/include/efw/io_base.h`，定义 `efw_io_kind_t`、`efw_io_base_t {name, kind, ctx}`、`efw_io_handle_t`、`efw_io_handle_from_hal/to_hal`、`efw_io_handle_from_comm/to_comm`、`efw_io_open/close`。新建 `efw/include/efw/io.h` 聚合 `io_base.h` + `hal/hal.h` + `comm/comm.h`。让 `hal.h` 的 `efw_hal_ops_t` 和 `comm.h` 的 `efw_comm_ops_t` 首成员为 `efw_io_base_t base`，删除重复的 `name/ctx` 字段。加 `_Static_assert(offsetof(...) == 0)`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_io -j4"

- [x] **Step 35: IO 基类实现与生命周期分派**
action: 在 `src/hal/hal_registry.c` 或新建 `src/io/io_registry.c` 实现 `efw_io_open/close`：HAL kind 调 `init`（close 可空），COMM kind 调 `open/close`。实现 subtype handle 与 `efw_io_handle_t` 的转换。更新 `efw_io` 的 CMake 源列表。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_io -j4"

- [x] **Step 36: IO 基类测试迁移**
action: 更新 `efw/tests/efw_async_hal_test.c` 和 `efw/tests/efw_stm32_uart_adapter_test.c` 的初始化为 `.base = { .name, .kind, .ctx }`；新建 `efw/tests/efw_io_test.c` 覆盖 `efw_io_open/close` 分派，并加入 CMake。运行 io 测试。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'async_hal|stm32_uart|io_' --output-on-failure"

- [x] **Step 37: Device 基类头**
action: 新建 `efw/include/efw/device_base.h`，定义 `efw_device_kind_t`、`efw_device_base_t {name, kind, io, ctx, init, deinit}`、`efw_device_handle_t` 及与 sensor/actuator handle 的转换。新建 `efw/include/efw/devices.h` 聚合 `device_base.h` + `sensor.h` + `actuator.h`。让 `efw_sensor_ops_t` 和 `efw_actuator_ops_t` 首成员为 `efw_device_base_t base`，删除重复的 `name/ctx/hal_name/comm_name`，统一用 `base.io`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_devices -j4"

- [x] **Step 38: Device 基类实现**
action: 修改 `src/device/sensor_registry.c`、`src/device/actuator_registry.c`，用 `base.io` 做绑定和 `init/deinit` 生命周期；保留 sensor `read`、actuator `enable/disable/write` 子类型回调。更新内置驱动的初始化。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_devices -j4"

- [x] **Step 39: Device 基类测试迁移**
action: 更新 `efw/tests/efw_device_contract_test.c` 的初始化为 `.base = { .name, .kind, .io, .ctx, .init, .deinit }`；新增设备绑定 IO、init/deinit、sensor read/actuator write 测试。运行 device 测试。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'device_contract' --output-on-failure"

- [x] **Step 40: Compute 基类头**
action: 新建 `efw/include/efw/compute_base.h`，定义 `efw_compute_kind_t`、`efw_compute_base_t {name, kind, ctx, reset, run}`、`efw_compute_handle_t` 及与 `efw_algo_handle_t` 的转换。新建 `efw/include/efw/compute.h` 聚合 `compute_base.h` + `algorithm/registry.h`。让 `efw_algo_ops_t` 首成员为 `efw_compute_base_t base`，删除重复的 `name/type/ctx/run`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor --target efw_compute -j4"

- [x] **Step 41: Compute 基类实现**
action: 修改 `src/algorithm/algorithm_registry.c` 和内置算法（pid/ramp/low_pass/moving_average/attitude_complementary/encoder_speed）的初始化，使用 `base` 字段；`efw_algo_run_handle` 调用 `base.run`。更新 `efw/tests/efw_algorithm_contract_test.c`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ctest --test-dir build/refactor -R 'algorithm_contract' --output-on-failure"

- [x] **Step 42: 更新 efw/examples**
action: 更新 `efw/examples/functional_app.c` 到最终 API：`efw_module_config_t` 内嵌、`efw_app_add_module(app, module, &handle)`、`efw_app_add_dependency(app, handles)`。确认示例输出仍为 t=0/20/40/60/80/100、sample=1/3/5/7/9/11、control=6。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake --build build/refactor -j4 && ./build/refactor/efw_functional_app_example | tail -2"

- [ ] **Step 43: P3 全量门禁**
action: 确认 legacy 符号清零、全量测试通过、示例 PASS。不进入 P4，直到用户确认。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_app_manifest_t\|efw_app_generated\|efw_scheduler_task_def_t\|efw_sm_handle_t' efw/include efw/src && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"
gate: human

## P4 死代码清理与最终审计

- [x] **Step 44: 删除死代码与旧测试**
action: 删除 P3 后不再编译的源文件、空目录、旧测试；从 `efw/CMakeLists.txt` 移除对应条目。用 `rg --files efw/tests` 核对 Test Disposition 表，确认没有遗留 manifest/generated 测试。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && cmake -S efw -B build/refactor -DEFW_BUILD_EXAMPLES=ON && cmake --build build/refactor -j4 && ctest --test-dir build/refactor --output-on-failure"

- [x] **Step 45: legacy 符号 grep 审计**
action: 在 `efw/include`、`efw/src`、`efw/tests`、`efw/examples` 搜索 `efw_app_manifest_t`、`efw_app_generated`、`efw_scheduler_task_def_t`、`efw_sm_handle_t`、name 运行期 API；确认零命中。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R 'efw_app_manifest_t\|efw_app_generated\|efw_scheduler_task_def_t\|efw_sm_handle_t' efw/include efw/src efw/tests efw/examples"

- [x] **Step 46: 公共头边界审计**
action: 确认 `efw/include/efw/efw.h` 只包含 core 头；确认 `efw/src/core`、`efw/src/app`、`efw/src/module` 不包含 `efw/hal`、`efw/comm`、`efw/device`、`efw/algorithm`、`efw/state`、`efw/debug`。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! grep -R '#include \"efw/\(hal\|comm\|device\|algorithm\|state\|debug\)' efw/src/core efw/src/app efw/src/module"

- [x] **Step 47: core 符号审计**
action: 用 `nm` 检查 `libefw_core.a` 不含 HAL/COMM/Sensor/Actuator/Algorithm/tools 符号。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && ! nm build/refactor/libefw_core.a | grep -E 'efw_(hal|comm|sensor|actuator|algo|cmd|debug|litetune)_'"

- [x] **Step 48: 最终 WSL 全量门禁**
action: 从干净构建目录重新配置/构建/测试，运行示例。确认所有 target 独立构建、ctest 100%、example PASS。
loop: false
max_iterations: 1
verify: wsl -d Ubuntu-22.04 -- bash -lc "cd /mnt/d/efw_studio && rm -rf build/refactor-final && cmake -S efw -B build/refactor-final -DEFW_BUILD_EXAMPLES=ON && cmake --build build/refactor-final -j4 && ctest --test-dir build/refactor-final --output-on-failure && ./build/refactor-final/efw_functional_app_example | tail -2"

- [x] **Step 49: 最终验收清单**
action: 逐项核对设计文档 §11 验收清单，记录结果。若有未完成项，回到对应阶段修复；全部通过后结束。
loop: false
max_iterations: 1
verify:
  type: human-review
  check: docs/designs/efw-refactor.md §11 所有复选框已确认，P4 门禁通过
gate: human
