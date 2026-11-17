# M4 迁移预检与真实样本盘点

日期：2026-11-17
命令：`python -m efw_studio.cli inventory examples --json`（只读，不修改任何工程）

## 1. 结论

- 现有 4 个蓝图样本全部是 v1，**没有一个非空样本可以立即迁移**。
- 唯一 `ready` 的是 `stm32_import_demo`，但它的模型只有平台元数据（components=0），不能算迁移成功。
- 迁移前必须补齐的能力集中在两类：record 转换的共享 context accessor、STM32 源码的 verified 索引。
- record 载荷与 `payload_publish_fn/payload_subscribe_fn` 已能转换为 v2 的 record topic + hooks；9 个 v1 preset 已补齐等价类型；绑定参数的每实例 context 已可生成。
- **M3.5-d 已完成**：GCC 兼容工具链（`-fsyntax-only -aux-info`）+ Keil `/target` 宏与 include 提供 verified 索引；struct 字段事实打通 `context.initial` 校验与 C99 指定初始化。`zhixianxunji` 的 19 个 `binding-unverified` 已全部消除，只剩 3 个需要显式 accessor 的预期阻断。
- `line_car` 只有 `efw.project.json`（CLI v1 模型），按 §12.3 不计入蓝图迁移；`stm32_g431_cmd_demo` 没有蓝图模型。

| 样本 | 版本 | 组件 | 模块/任务 | 话题（record） | 结果 | blocker 主因 |
|---|---|---:|---|---|---|---|
| `blink_demo` | v1 | 6 | 1/1 | 0 | BLOCKED(5) | 3 个空绑定、`scale` 属性、发布者无话题 |
| `component_binding_demo` | v1 | 4 | 0/1 | 0 | BLOCKED(4) | 2 条旧端口连线、context 未显式声明、`scale` |
| `stm32_import_demo` | v1 | 0 | 0/0 | 0 | READY(empty) | 仅平台元数据 |
| `zhixianxunji/mishiduobao_f103` | v1 | 40 | 6/6 | 3（3） | BLOCKED(3) | 3 个 record 转换缺共享 context accessor |
| `line_car` | CLI | - | - | - | 不计入 | `efw.project.json` 非蓝图 |

汇总：蓝图 4 个（v1=4、v2=0、非法=0），就绪 1 个（空模型），blockers 12 个，CLI 工程 1 个。

blocker 分布：

```text
binding-empty                 3
context-accessor-required     3
context-required              1
prop-unsupported              2
topic-ref-missing             1
unknown-port                  2
```

`component_binding_demo` 用显式上下文参数复跑后只剩 2 个 `unknown-port`：

```bash
python -m efw_studio.cli migrate examples/component_binding_demo --dry-run \
  --context-type SensorContext --context-header src/components.h
```


## 2. 预检器已验证的行为

`plan_migration()` 已覆盖 §12.2 的转换规则，并用测试固定：

- `x/y` 进入 `layout.json`，负坐标原样保留。
- 字符串端点转对象；link ID 由端点和边种类稳定生成；数组重排不改变候选模型。
- publisher 的 `in` 明确改名为 v2 的 `run`。
- 旧 `run_fn/read_fn/write_fn` 转 `bindings.run`；参数按旧契约 data 输入顺序映射，并标记 `binding-arg-order-assumed` 警告。
- 有真实签名时按 C 形参数量判断 context；没有 verified 事实时不臆造 context 参数。
- `state.state.initial` 的字符串写法归一为布尔；state 之间的连线转 `transition` 并补 `priority=0`。
- 根层可执行节点在无模块时包装为 `root_module`，保留原组件 ID。
- v1 隐式 topic 路由缺投影连线时补齐，并标记 `topic-route-synthesized`。
- 非空 `flows/signals/events/machines` 逐项阻断；record 载荷写入 `types[]`，旧转换函数映射为 topic `hooks`（需要显式 context 与 verified 定义）。
- dry-run 不写盘（测试对比运行前后的文件字节）。
- token 覆盖原模型、源码快照、v1/v2 注册表与迁移器版本；输入变化时 token 变化。
- 无 blocker 时继续跑完整 `check_project`，通过后才 `ready=true`。

同时修复了一个真实缺陷：`read_source_files` 保留 CRLF 会让 pycparser 直接解析失败，导致所有 Windows 工程都被误判为 `binding-unverified`。现在摘要仍按原始字节计算，解析与展示统一为 LF。

## 3. 逐项缺口

### 3.1 record 载荷与转换函数（已实现，剩余 context 声明）

record 现在有完整的 v2 表达：

- `types[]` 声明 `c_type/header`，槽位与 topic 使用 `record:<id>`；
- 槽位按值拷贝（set 接收指针、get 写到调用方缓冲），topic 存储使用 `sizeof(T)`；
- `payload_publish_fn/payload_subscribe_fn` 转换为 topic `hooks`：publish 在入队前调用，subscribe 在出队后、写槽位前调用；
- 函数签名要求 `void hook(T *, const Ctx *)` / `void hook(const T *, Ctx *)`，context 通过 `Ctx *accessor(void)` 获取，全部必须是 verified 事实。

剩余阻断是 `context-accessor-required`：v1 模型没有 `context.c_type/header/accessor`，迁移必须显式提供，不能猜全局指针：

```bash
python -m efw_studio.cli migrate <project> --dry-run \
  --context-type RobotContext --context-header robot_context.h --context-accessor RobotContext_Global
```

`zhixianxunji` 的 3 个话题共用一个 `RobotContext`，用上述参数即可转换为 hooks；前提是相关函数先获得 verified 定义（见 3.4）。

### 3.2 旧预设类型（已实现）

9 个 v1 preset 已作为 `role: preset` 注册到 v2，统一 `extends: system.action`：

| v1 类型 | v2 类型 | 类别 |
|---|---|---|
| `sensor.imu` / `sensor.encoder` / `input.command` | 同名 preset | 输入设备 |
| `control.line` | 同名 preset | 处理逻辑 |
| `actuator.motor` / `ui.display` / `ui.service` | 同名 preset | 输出设备 |
| `telemetry.command` / `telemetry.publish` | 同名 preset | 通信 |

v1 定义里这 9 个类型只有 `run`（event）与 `done`（event）两个控制端口，没有 data 端口，函数契约都是 `void f(void)`；`system.action` 恰好是同形状基类，因此保留类型名与标签、继承端口与绑定契约即可，不需要伪造专用组件。迁移后 `run_fn` 仍转换为 `bindings.run`，`unsupported-component-type` 全部消除。

限制：preset 的 `port_policy` 为 `fixed`，实例不能再声明 data 端口；现有样本没有这种用法，若未来出现需要改用通用适配件或新增专用 preset。

### 3.3 context（绑定已实现；共享 accessor 仅用于钩子）

v1 的 `first_record_pointer` 由函数卡推断，模型里没有 `context.c_type/header`。现在：

- v2 绑定 context 生成已实现：每个实例声明独立的静态 `Ctx`，绑定参数传 `&efw_context_<node>`；同一函数绑定到多个实例时互不共享状态（Host 样本 `context_demo` 用两个实例验证各自累计到 2）。
- 迁移必须显式提供 `--context-type/--context-header`；迁移器用 verified 首参校验类型，丢失声明报 `context-required`，类型不符报 `context-signature`。
- `context.initial` 已可用：迁移器用工具链预处理候选 context 头文件，得到 verified struct 字段事实后，才允许把 `scale` 写入 `context.initial`；无字段事实时仍报 `context-initial-unverified`。
- `zhixianxunji` 的 `RobotContext_Global()` 是共享上下文，只用于 record 转换钩子（`--context-accessor`）；不把它注入绑定参数，避免把全局别名冒充每实例状态。

### 3.4 源码 verified 索引（已实现）

`component_binding_demo` 的 `components.c` 依赖 `SensorContext`，`zhixianxunji` 的大量 TU 依赖 STM32 头文件与条件编译。现在由 `efw_studio/source/toolchain.py` 提供 verified 索引：

- 用 GCC 兼容的 `-std=c11 -fsyntax-only -aux-info` 逐个 TU 编译，只接受项目内文件、`F` 定义与 `C` 声明；
- 构建上下文来自 v2 `build.defines/extra_include_roots`、`platform.include_roots`，v1 读取 Keil `.uvprojx` 的首个 `<Target>` 宏与 include；CLI `--define NAME=VALUE` 可覆盖；
- 工具探测顺序 `EFW_CC` → `arm-none-eabi-gcc` → `gcc`，Windows 下回退 `wsl -e <tool>`；
- 单 TU 编译失败回退 pycparser 并 warn `toolchain-compile-error`，没有工具链时全体回退并 warn `tooling-missing`，警告不阻断其他 TU；
- 返回值顶层限定符（如 `__NO_RETURN` 展开出的 `volatile void`）规范化后再比较签名，避免同一函数的声明/定义被误判为矛盾。

`zhixianxunji` 的 3 个 TU 已能完整索引，`binding-unverified` 归零；剩余 3 个 blocker 是需要显式 `--context-accessor` 的 record 转换函数，属于预期的人工声明。


### 3.5 样本自身需要清理

- `blink_demo`：3 个适配件没有函数，`scale` 在 v2 无对应属性，发布者没有话题。
- `component_binding_demo`：`processor1.raw`、`actuator1.value` 两个端口早于当前契约；应改为 `in`，或确认是否保留旧端口别名。

这些是样本陈旧，不应由迁移器猜测重命名。

## 4. 建议顺序

1. ~~**M3.5-a**：record 载荷 + 转换函数（直接解锁 `zhixianxunji` 的 3 个话题）。~~ 已完成：record 槽位/topic/codegen、topic hooks 与迁移映射。
2. ~~**M3.5-b**：9 个旧 preset 的 v2 等价类型（决定保留 preset 还是降级）。~~ 已完成：同名 `role: preset` 继承 `system.action`。
3. ~~**M3.5-c**：绑定参数的显式 context 契约与生成（含 `RobotContext` 迁移规则）。~~ 已完成：每实例静态 context、绑定参数生成与迁移校验；`context.initial` 待 struct 字段事实。
4. ~~**M3.5-d**：STM32 TU 的 verified 索引能力（目标宏/include/预处理）。~~ 已完成：工具链 aux-info 索引、Keil 构建上下文、struct 字段事实与 `context.initial`。`zhixianxunji` 19 → 3 个预期 blocker；`component_binding_demo` 6 → 2（显式 context 参数时）。
5. 清理两个陈旧 demo，或在迁移报告中明确标注为“样本需更新”。
6. 以上完成后再实现 `migrate --apply`：token 比对、`.efw/backups/`、失败原样保留、迁移后 `efw check` 必须无 error。

在 1–4 完成前，`apply` 不应开放；dry-run 已能给出完整 blocker，不会写坏工程。

## 5. 复现

```bash
python -m efw_studio.cli inventory examples          # 人类可读
python -m efw_studio.cli inventory examples --json   # 机器可读
python -m efw_studio.cli migrate examples/zhixianxunji/mishiduobao_f103 --dry-run --json
python -m efw_studio.cli migrate examples/component_binding_demo --dry-run --json \
  --context-type SensorContext --context-header src/components.h
```

对应测试：`tests/compiler/test_migration.py`（16 个用例，覆盖转换、阻断、record hooks、preset、绑定 context、只读、token、盘点）。
