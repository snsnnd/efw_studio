# M4 迁移预检与真实样本盘点

日期：2026-11-17
命令：`python -m efw_studio.cli inventory examples --json`（只读，不修改任何工程）

## 1. 结论

- 现有 4 个蓝图样本全部是 v1，**没有一个非空样本可以立即迁移**。
- 唯一 `ready` 的是 `stm32_import_demo`，但它的模型只有平台元数据（components=0），不能算迁移成功。
- 迁移前必须补齐的能力集中在四类：record 载荷、旧预设类型、context 声明、STM32 源码的 verified 索引。
- `line_car` 只有 `efw.project.json`（CLI v1 模型），按 §12.3 不计入蓝图迁移；`stm32_g431_cmd_demo` 没有蓝图模型。

| 样本 | 版本 | 组件 | 模块/任务 | 话题（record） | 结果 | blocker 主因 |
|---|---|---:|---|---|---|---|
| `blink_demo` | v1 | 6 | 1/1 | 0 | BLOCKED(5) | 3 个空绑定、`scale` 属性、发布者无话题 |
| `component_binding_demo` | v1 | 4 | 0/1 | 0 | BLOCKED(6) | 3 个函数无 verified 定义、2 条旧端口连线、`scale` |
| `stm32_import_demo` | v1 | 0 | 0/0 | 0 | READY(empty) | 仅平台元数据 |
| `zhixianxunji/mishiduobao_f103` | v1 | 40 | 6/6 | 3（3） | BLOCKED(38) | 9 种旧预设、3 个 record 话题、16 个函数无 verified 定义 |
| `line_car` | CLI | - | - | - | 不计入 | `efw.project.json` 非蓝图 |

汇总：蓝图 4 个（v1=4、v2=0、非法=0），就绪 1 个（空模型），blockers 49 个，CLI 工程 1 个。

blocker 分布：

```text
binding-unverified           19
record-conversion-required   10
unsupported-component-type    9
binding-empty                 3
record-payload                3
prop-unsupported              2
unknown-port                  2
topic-ref-missing             1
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
- 非空 `flows/signals/events/machines` 逐项阻断；record 载荷写入 `types[]` 但阻断生成。
- dry-run 不写盘（测试对比运行前后的文件字节）。
- token 覆盖原模型、源码快照、v1/v2 注册表与迁移器版本；输入变化时 token 变化。
- 无 blocker 时继续跑完整 `check_project`，通过后才 `ready=true`。

同时修复了一个真实缺陷：`read_source_files` 保留 CRLF 会让 pycparser 直接解析失败，导致所有 Windows 工程都被误判为 `binding-unverified`。现在摘要仍按原始字节计算，解析与展示统一为 LF。

## 3. 逐项缺口

### 3.1 record 载荷（阻塞 `zhixianxunji`，3 个话题 / 7 个节点）

`SensorSample`、`MotorCommand`、`RobotStatus` 已能生成 `types[]` 条目，但：

- `codegen` 只支持标量槽位与 publish/poll 载荷，record 返回 `EFW0340`。
- `payload_publish_fn/payload_subscribe_fn` 目前按 blocker 保留，没有等价转换方案。

迁移真实工程前，必须先在 M3.5 实现 record 槽位、topic record 载荷与转换函数策略，否则只能手工改写工程。

### 3.2 旧预设类型（阻塞 `zhixianxunji`，9 种）

`actuator.motor`、`control.line`、`input.command`、`sensor.encoder`、`sensor.imu`、`telemetry.command`、`telemetry.publish`、`ui.display`、`ui.service` 不在 v2 注册表。两个选择：

1. 在 v2 注册表补齐等价 preset（保留类型身份，推荐）；
2. 迁移时降级为通用适配件（会丢失 preset 语义，不推荐静默做）。

### 3.3 context（阻塞 `component_binding_demo`）

v1 的 `first_record_pointer` 由函数卡推断，模型里没有 `context.c_type/header`。v2 要求显式声明，`codegen` 也尚未生成 context。真实工程 `zhixianxunji` 通过 `RobotContext_Global()` 共享上下文，迁移需要单独设计，不能复制全局指针。

### 3.4 源码 verified 索引（19 个函数）

`component_binding_demo` 的 `components.c` 依赖 `SensorContext`，`zhixianxunji` 的大量 TU 依赖 STM32 头文件与条件编译，pycparser 只能得到 discovery。按 §23.2，这些函数不能生成。需要：

- 为目标 TU 提供有效宏/include 上下文后预处理，再解析；
- 或在 M6 的构建门禁中接入目标编译器；
- 不能把 regex 结果升级为 verified。

### 3.5 样本自身需要清理

- `blink_demo`：3 个适配件没有函数，`scale` 在 v2 无对应属性，发布者没有话题。
- `component_binding_demo`：`processor1.raw`、`actuator1.value` 两个端口早于当前契约；应改为 `in`，或确认是否保留旧端口别名。

这些是样本陈旧，不应由迁移器猜测重命名。

## 4. 建议顺序

1. **M3.5-a**：record 载荷 + 转换函数（直接解锁 `zhixianxunji` 的 3 个话题）。
2. **M3.5-b**：9 个旧 preset 的 v2 等价类型（决定保留 preset 还是降级）。
3. **M3.5-c**：显式 context 契约与生成（含 `RobotContext` 迁移规则）。
4. **M3.5-d**：STM32 TU 的 verified 索引能力（目标宏/include/预处理）。
5. 清理两个陈旧 demo，或在迁移报告中明确标注为“样本需更新”。
6. 以上完成后再实现 `migrate --apply`：token 比对、`.efw/backups/`、失败原样保留、迁移后 `efw check` 必须无 error。

在 1–4 完成前，`apply` 不应开放；dry-run 已能给出完整 blocker，不会写坏工程。

## 5. 复现

```bash
python -m efw_studio.cli inventory examples          # 人类可读
python -m efw_studio.cli inventory examples --json   # 机器可读
python -m efw_studio.cli migrate examples/zhixianxunji/mishiduobao_f103 --dry-run --json
```

对应测试：`tests/compiler/test_migration.py`（11 个用例，覆盖转换、阻断、只读、token、盘点）。
