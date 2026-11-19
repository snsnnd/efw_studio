# 蓝图契约 v2 设计文档

- 状态：首版设计基线已确定（rev.4；实现尚未切换，扩展门禁见 §24）
- 修订日期：2026-11-15
- 范围：蓝图契约、源码绑定、编译器分层、执行时序、生成物、迁移、CLI/RPC 与前端接入
- 归属：EFW Studio 蓝图子系统
- 前置阅读：`docs/EFW_FOUNDATION.md`、`docs/EFW_LONG_TARGET.md`、`docs/ARCHITECTURE.md`

## 0. 阅读约定与文档边界

本文回答：**模型如何表达、谁负责解释、如何编译执行、通过什么接口使用、如何证明正确。**

- **现状**：已经能在当前仓库找到的实现；引用现有文件或 C API。
- **v2 约定**：rev.3 已选择的目标行为，是后续实现和验收依据；不是当前运行代码已经提供的能力。
- **后续能力**：不属于最小闭环；不得仅凭本文出现接口就声称已经支持。
- 文中的 JSON 完整示例必须是合法 JSON；TypeScript/Python/C 代码块是目标接口说明，不表示这些定义已经存在。
- “单一事实来源”分三层：JSON Schema 定义结构；注册表定义组件契约；Python 编译器定义解析、校验与执行计划。Schema 生成类型，**不会自动生成图语义**。
- 本次只修订设计，不切换运行代码、不迁移用户工程、不修改现有公共 C ABI。

### 0.1 与其他文档的关系

| 文档 | 负责内容 | v2 实施时的处理 |
|---|---|---|
| `docs/EFW_FOUNDATION.md` | 生命周期、所有权、实时路径与通道约束 | 必须遵守，不另建 Scheduler/并发模型 |
| `docs/EFW_LONG_TARGET.md` | 框架、目标平台与硬件证据 | 保留；蓝图验收不能替代其 HIL 门禁 |
| `docs/ARCHITECTURE.md` | 当前 Studio 与已有 RPC/文件安全约定 | 保留当前行为描述；对应实现切换时同步修订 |
| `docs/PORT_PROTOCOL.md` | v1 端口与执行约定 | 迁移期间明确为 v1；v2 生效后更新或归档 |
| `docs/archive/2026-10-14-studio-refactor-plan.md` | 最小编辑器的历史建设方案 | 已归档，不再作为 v2 的开工清单 |

不把文档冲突留给实现者猜测：rev.3 已关闭的选择记录在 §23，剩余扩展与验证门禁记录在 §24。后续改变已确定选择必须更新决策、schema 与测试，不能由实现者自行分叉。保留现有 Electron/浏览器宿主；不把切换 VS Code 插件作为本次重构前提。

### 0.2 导航

- §1–§4：问题、目标、决策、组件角色。
- §5–§10：连线、槽位、执行、文件模型、函数绑定、注册表。
- §11–§16：生成与运行时、迁移、验证、风险、评审项、实施阶段。
- §17–§22：Python 编译接口、RPC、CLI、前端契约、诊断、代码落点。
- §23：本轮确定的适配件、C 索引、启动依赖、IR、profile 与提交语义。
- §24：复查结果、明确延期项和实现前后需取得的证据。

---

## 1. 要解决的问题

蓝图已经是这个产品的核心差异点，但当前实现（v1）有五个结构性问题，且都不是“加个功能”能修的。

| # | 问题 | 现状证据 |
|---|---|---|
| P1 | **数据跨 tick 丢失**：data 边生成的是任务函数内的局部变量，函数返回即销毁 | `efw_studio/project.py` 的 `emit_chain()` 用局部 `outputs` 字典存值，作用域限于一次调用 |
| P2 | **没有稳定观测契约**：存在临时局部变量，但没有稳定 ID、类型与观测描述 | 变量名临时生成（`<node>_<port>`），未形成可供波形/LiteTune 消费的槽位清单 |
| P3 | **生成顺序依赖 JSON 数组顺序**：`links` 重排一次，生成的 C 就变一次 | `successors` 按 `links` 遍历顺序追加，随后 DFS 决定执行顺序 |
| P4 | **端口名必须等于 C 参数名**：靠名字撞运气，不是显式契约 | `resolve_expr(f"{node_id}.{param_name}", outputs)` 直接用参数名回查 |
| P5 | **失败静默**：取不到值或函数缺失时整个 runtime 返回 `None`，无错误码、无定位 | `emit_chain()` 中 `failed = True` 后直接 `return None` |

此外还有三个一致性问题：

- **两代模型并存**：`ui/types.ts` 的 `EfwModel` 里 `signals / events / flows / machines` 标注为 legacy read-only，现役是 `components / links`。
- **分类维度混用**：`task.tick`（调度锚点）与 `processor.custom`（业务绑定）同属“处理逻辑”；`control.line`（领域预设）与 `sensor.custom`（通用适配）平级。
- **布局与语义同文件**：节点 `x/y` 写在 `efw.json` 里，拖动节点即产生业务 diff。

### 1.1 已核实的额外风险

- `project.py` 同时包含项目 I/O、源码索引、校验和三条组件生成路径，职责不清。
- `task.tick` 是否填写 `period_ms` 会改变生成路径；临时项目中，同一 `logic.if` 图由正确分支变为两条分支都调用，分析仍通过。
- `generate_preview()` 没有统一的“检查失败则拒绝生成”闸门；缺失函数时可以成功返回缺少业务调用的产物。
- 前后端分别实现模块端口、函数端口和部分连接规则，共用注册表仍不能保证语义一致。
- 当前测试大量检查生成字符串是否存在，无法证明分支互斥、运行顺序和数值正确。

以上必须进入失败回归；不能通过换目录或更新 golden 文件掩盖行为退化。

---

## 2. 目标与非目标

### 目标

1. 蓝图模型收敛为**单一版本化 schema**，生成 TS/Python 结构类型；业务语义只由一个编译器解释。
2. 数据流具备**跨 tick 保留**与**默认可观测**能力。
3. 生成结果**确定**：相同语义模型、源码快照、注册表、编译器版本、平台配置与选项产生相同产物；集合数组重排不改变结果。
4. 跨模块数据必须**显式**经过话题，编译器只校验、不代劳。
5. 业务生成做到 **L2**：胶水 + PID / 滤波 / 限幅 / 斜坡，生成物可审计。
6. 错误**可定位**：错误码 + JSON Pointer + 稳定节点/连线 ID；前端再由布局解析画布位置。
7. 保持换壳能力：后端与协议与前端解耦（已有 stdio JSON Lines 契约）。

### 非目标

- 不扩建通用 IDE；保留当前编辑器，不在本次重构中重写 Git、调试器或扩展市场。
- 不做通用 RTOS / MPMC 运行时。
- 不支持任意深度图谱（两层封顶）。
- 不在蓝图里画函数体、寄存器配置、include 关系。
- 第一版不做可自由编辑的表达式，也不预留没有校验语义的 L3 字段。
- 不在最小闭环中实现任意异步 C 函数调用、热更图结构、多发布者话题、跨设备网络或通用插件 pass 系统。

### 2.1 最小闭环

首个可交付版本只要求：一个模块、一个周期任务、标量 C 函数绑定、持久槽位、Host 编译执行、统一错误诊断和确定性产物。分支、话题、状态机在同一架构上逐项加入；尚未实现的节点必须返回能力错误，不能降级为空操作。

---

## 3. 决策记录

| 编号 | 决策 | 说明 |
|---|---|---|
| **D1** | **目标硬切，过程可回退** | v2 完成迁移验收后仅支持 v2；迁移器单独读取 v1。先保护原工程，再删除旧读取/生成路径，不在新编译器中长期双轨运行。 |
| **D2** | **声明与内置实现分工固定** | 预设通过 `extends` 继承；新增执行语义必须由内置实现处理。禁止项目组件包注入 Python/JS 代码。 |
| **D3** | **槽位归输出端口** | 一个 data 输出只有一个逻辑槽位，fan-out 共用；连线不拥有独立存储。默认保留、只读可观测。 |
| **D4** | **L2 优先复用运行时** | 生成参数、状态和调用胶水，优先调用 `efw/` 现有算法，不复制第二套 PID/滤波实现。 |
| **D5** | **三阶段绑定，保存与编译分离** | `init/run/stop` 各自有显式签名映射。允许保存未完成模型；检查报告错误；有 error 时不生成、不构建。 |
| **D6** | **一组件一描述文件** | 内置、原生、算法和适配件均有数据描述；需要代码的部分位于编译器/运行时。项目包只能新增受约束的预设，不能静默覆盖内置 ID。 |
| **D7** | **明确两层、通信显式** | 两层指根协调图 + 模块内部图，不允许模块嵌套。模块聚合端口只暴露 publisher/subscriber，跨模块必须经过显式 topic。 |
| **D8** | **语义、布局、锁文件分离** | `efw.json` / `layout.json` / `efw.lock` 独立；沿用 `generated/`、`src/`、`board/` 和导入工程源码目录，不做无关改名。 |
| **D9** | **编译为执行计划再生成** | 单一解析 IR、单一调度规划；生成器不得再遍历原始 JSON 猜时序。Kahn 就绪集合也必须稳定排序。 |
| **D10** | **区分当前值与上一周期值** | data 连线通过 `read: current/previous` 明确新鲜度；只有 current 建立即时依赖。previous 是显式周期边界。 |
| **D11** | **状态迁移不是调用链** | 状态迁移允许回环与 state.enter 汇入，独立编译为状态机 region，不参与普通 DAG 的环检测。 |
| **D12** | **唯一执行 owner** | 生成任务使用 `efw_scheduler_task_descriptor_t`；不再叠加 `HAL_GetTick()` 周期判断或第二个 runtime pump。 |
| **D13** | **监测不等于写权限** | 输出槽位始终只读；在线参数独立描述、显式授权，在安全周期边界提交。 |
| **D14** | **端口显式声明，不锁死 f32** | 通用适配件可声明 0..16 个输入/输出 data 端口；预设冻结契约；函数签名只校验，不决定持久端口名。 |
| **D15** | **目标上下文验证源码** | 用真实预处理配置 + AST 形成可信签名；regex 只做发现，无法证明时报 EFW0212；不在首版引入 Clang 强依赖。 |
| **D16** | **启动依赖显式** | module.init_after 形成配置 DAG；prepare → 应用绑定 handle → configure；失败后本 epoch 不重试启动。 |
| **D17** | **首版观测只读，在线写入延期** | 生成只读描述与镜像身份；不承诺现有 LiteTune 提供批次原子提交或已生效确认；tuning.writable=true 在首版明确拒绝。 |
| **D18** | **提交结果可查询、重放幂等** | commit 使用 operation_id 和持久结果记录；超时只停止等待，不能被解释为写入已取消。 |

以上为 rev.3 的设计选择；不得把“设计已确定”当作“接口已实现”。§23 将其补成具体接口，§24 区分设计未定项和实现验证事项。

---

## 4. 组件类型系统

按**契约形态**分类（不按业务方向），共六类；UI 仍可按输入/控制/输出等业务分类展示，两者不能混作类型判定：

| 角色 | 本质 | 现有组件 | 绑 C 函数 | 扩展成本 |
|---|---|---|---|---|
| **A. 结构件** | 决定“谁在什么时候跑” | `module`、`task.tick`、`task.init` | 否 | 编译器内置 |
| **B. 原语** | 控制流与通信路由 | `logic.if`、`state.state`、`state.branch`、`event.publisher` / `subscriber` / `topic` | 否 | 极高（改引擎） |
| **C. 适配件** | 图与用户代码的 1:1 桥 | `system.action`、`sensor.custom`、`processor.custom`、`actuator.custom`、`input.command`、`telemetry.command` / `publish` | 是 | 低 |
| **D. 预设件** | 适配件 + 固定端口与默认值 | `sensor.imu`、`sensor.encoder`、`actuator.motor`、`control.line`、`ui.display`、`ui.service` | 是（继承基类） | 近乎为零 |
| **E. 原生适配** | 生成器直接产出平台代码 | `hal.gpio_in`（及未来 `hal.adc` / `hal.pwm`） | 否（生成 HAL 调用） | 高（每平台一份模板） |
| **F. 算法节点（L2 新增）** | 调用固定算法实现 | `control.pid`、`filter.lowpass`、`math.clamp`、`math.ramp` | 否 | 中（契约 + 适配 + 测试） |

### 4.1 硬规则

1. **原语不绑业务函数**：B 类无 `bindings`，执行语义固定。
2. **适配件编译前必须绑定**：C 类缺少合法 `bindings.run` 即 error，但允许保存草稿。
3. **预设必须继承**：D 类只能继承允许的基类，不重新声明同一套执行语义。
4. **角色不能由实例改写**：组件实例不能把 `logic.if` 配成普通函数节点，或把适配件配置成内置算法。
5. **逻辑语义不通过 catalog 配置**：`logic.*` / `state.*` 是蓝图原语，执行语义由编译器生成，没有 `emit` / `bindings`；旧 CLI catalog 已下线，v2 组件契约见 `component_registry/` 与 §10。

### 4.2 判断规则

> 新组件是否需要**新的执行语义**？
> 需要 → 代码路径（B / E / F）；只是“新的端口 / 类型 / 默认值组合” → 数据路径（C / D）。

### 4.3 模块与任务归属

- `module` 本身也是 `components[]` 中的节点，不另设顶层 `modules[]`。
- 根图只放 `module` 与 `event.topic`；可执行节点必须位于模块内。
- 一个模块最多一个 `task.init`、一个 `task.tick`；允许只有 init 的启动模块。
- 普通节点没有独立 `period_ms`。需要不同执行周期时拆模块，用 topic 交换快照/消息。
- 模块的 `source_dir` 只是绑定候选范围，不决定 C 可链接性；公共头文件及共享类型由平台 include 配置解析。
- 同一函数可以被不同实例绑定，但每个实例有独立 context；生成器不会自动克隆函数中的全局/static 状态。
- module 的 `init_after: string[]` 显式引用前置模块，默认空数组；配置按依赖拓扑排序，仅在同样就绪时按模块 ID 排序。初始化依赖不改变周期任务运行顺序。

### 4.4 逻辑能力的归属

蓝图要能完整做出一个项目，缺的不是更多组件，而是控制流的表达与生成。判断、分支、状态机、循环按**编译期原语**落地，不按可注册组件落地：

| 能力 | 落地层 | 运行时来源 | 首版口径 |
|---|---|---|---|
| 判断 / 分支 | `logic.if` → guarded region（§7.2） | 无（生成 `if`） | M3 |
| 状态机 | `state.state` / `state.branch` / transition → state region（§7.3） | `efw/include/efw/logic.h` | M3 |
| 周期循环 | `task.tick` 的 `period_ms` | `efw_scheduler` | 已有 |
| 迭代循环 | 下沉到 F 类算法节点，`for` 留在 C 实现内 | 被调算法内部 | 首版确定 |

- 状态机的**语义归 Studio**：状态集、转移、`priority` 排序、pending 事件与「每 release 最多一次迁移」都由 §7.3 定义，编译器负责生成。
- **执行机制由 Studio 生成器内联产出**（rev.4 定案）：state region 生成状态枚举、静态上下文，以及每个 release 执行一次的 `switch` 派发 + 迁移判定，不调用 `efw_sm_*`，也不要求打开 `EFW_ENABLE_STATE_MACHINE`。
- 这样定的依据：库侧 `efw/src/logic/state_machine.c` 实现与契约测试齐全，但 `examples/stm32_g431_cmd_demo` 与 `examples/zhixianxunji/mishiduobao_f103` 都把 `EFW_ENABLE_STATE_MACHINE` 设为 0——库内没有真实使用方；且 `logic.h` 的「不提供注册表」与 `config.h` 的「状态机注册表」互相矛盾，该模块仍处旧形态到值类型形态的迁移中间态，不适合固化成语义契约。
- 连带影响：`modules.state_machine` / `state_machines` 在 Studio 生成中不再有功能意义（字段暂留，避免破坏既有工程）；`efw/src/logic/` 的去留属于库公共 API 的独立决定，不由本设计处置。
- 迭代循环不在图里画回边：图保持 DAG，才能保住 D9 的确定性执行计划、§2「不支持任意深度图谱」的边界，以及 D11 只给状态迁移的环检测豁免。需要遍历的算法（滑动平均、查表、拟合）做成 F 类节点，由注册表声明单次调用的复杂度，不做图级展开。
- 图内计数迭代（`logic.loop`：计数上限 + 迭代体 region）不是首版能力，列入 §15.3。

---

## 5. 连接语义

### 5.1 两种通道

| 通道 | 语义 | 生成形态 |
|---|---|---|
| `event` | 一次任务 release 内的控制令牌 | 就绪标志/条件调用，不是跨模块同步回调 |
| `data` | 有类型的输出槽位引用 | 当前 release 的新值或 release 开始时的历史快照 |

两种通道**不可互连**。

### 5.2 Fan-in / Fan-out

| 组合 | 是否允许 | 说明 |
|---|---|---|
| event 输出 → 多个 event 输入 | ✅ | 一个 tick 触发多条链路是常态 |
| 普通 event 输入 ← 多个 event 输出 | ❌ | 如需合并，须有已实现的显式 merge 契约；首版不提供通用 merge |
| data 输出 → 多个 data 输入 | ✅ | 一个槽位多处消费，只计算一次 |
| data 输入 ← 多个 data 输出 | ❌ | 需显式 merge 或 selector 节点 |

例外：`kind: transition` 的状态迁移边允许多个前驱指向同一 `state.state.enter`，每个状态机每次 release 最多提交一次迁移；这不是普通 event fan-in。

### 5.3 类型规则

- `value_type` 必须严格相等，**禁止隐式转换**（`f32 → i32` 不许截断）。
- 需要类型转换时，必须放置显式 `math.convert` 节点。
- 标量支持 `bool/i8/u8/i16/u16/i32/u32/f32`；`void` 仅用于无载荷 event，不允许 data/slot 使用。
- 普通 event 控制端口固定 `void`；跨模块载荷放在 topic 的 data 端口，不重复塞入控制令牌。
- 记录类型使用 `record:<id>`，引用顶层 `types[]`。其 `c_type`、项目相对 `header` 和规范化字段签名共同决定类型摘要；不能仅凭 C 类型名字相同就认定兼容。
- 指针、union、可变长数组、位域和无法解释的编译器扩展不作为首版消息载荷；无法证明类型兼容时报错，不猜 ABI。
- 首版只保证同一目标镜像内的 C 记录复制，不把内存布局当作跨设备线格式。
- `math.convert` 只有在注册表和目标后端实际实现后才允许使用；需明确舍入、溢出与 NaN 策略，未实现时返回能力错误。

### 5.4 作用域

- 普通连线只允许**同层**（同一 parent）。
- 模块内部 publisher/subscriber 由编译器投影到根图，不递归暴露所有函数端口。
- 投影端口固定命名：`publish_<publisher_id>`、`publish_<publisher_id>_payload`、`subscribe_<subscriber_id>`、`subscribe_<subscriber_id>_payload`。
- 根图仅允许 module.publisher → topic → module.subscriber；禁止模块之间直接传 data/event。
- topic 身份以 `event.topic` 节点 ID 为准，publisher/subscriber 使用 `props.topic_ref` 引用；名称只用于展示与观测，不以字符串名字碰巧相等推断连接。
- 父模块端口投影与 topic 连线解析成通信 IR，**不展开为跨模块函数调用边**。

### 5.5 连线种类与读取模式

```ts
type PortRef = { node: string; port: string };
type ConnectionLink = {
  id: string;
  kind: 'connection';
  channel: 'event' | 'data';
  from: PortRef;
  to: PortRef;
  read?: 'current' | 'previous';
};
type TransitionLink = {
  id: string;
  kind: 'transition';
  channel: 'event';
  from: PortRef;
  to: PortRef;
  priority?: number;
};
```

- `read` 仅允许模块内部的 data connection 使用，省略等于 `current`。
- `current`：源输出必须在**本次所属任务 release** 成功更新；形成生产者先于消费者的依赖。
- `previous`：读取本次 release 开始时捕获的源槽位值，不要求生产者本次执行，不形成即时依赖，也不触发下游。
- 根图 data 路由不接受 `read`；topic 的 latest/queue 策略决定跨任务读取方式。
- `transition` 只允许同模块、同 machine 的状态/状态分支端口，不能与普通调用边混用。
- transition 的 `priority` 是有符号 32 位整数，默认 0；只在最终指向 state.enter 的边上使用，中间 state.run → branch.in 不接受该字段。
- 编译器以端口契约核对 `channel`；显式字段与端口不符仍报错，不能以连线字段覆盖端口类型。

---

## 6. 数据流

### 6.1 槽位（Slot）

每个实际生产值的 data 输出端口对应一个逻辑槽位；没有消费者但需要观测的输出也有槽位。模块投影端口和根图 topic 路由只是别名/通信边界，不另分配重复逻辑槽位；subscriber 的本地 payload 输出才是目标模块中的新槽位。以下为**编译器输出的 ResolvedSlot**，不是连线格式：

```json
{
  "id": "slot/sensor/value",
  "owner": { "node": "sensor", "port": "value" },
  "module": "sensing",
  "value_type": "f32",
  "name": "sensing.sensor.value",
  "initial": 0.0,
  "observable": true,
  "writable": false,
  "storage": "static",
  "consumers": ["l_sensor_control"]
}
```

规则：

- **稳定 ID**：`slot/<component_id>/<port>`，不依赖数组下标、消费者数量、显示名称或坐标。
- **默认名**：`<module_id>.<component_id>.<port>`；`slots[]` 可覆盖显示名、初值与可观测性，不覆盖推导类型和存储策略。
- **唯一性**：槽位 ID 全项目唯一；自定义观测名也全项目唯一。改显示名不改 ID；改组件 ID 必须更新引用并作为显式重命名操作。
- **作用域**：模块私有，不允许普通槽位直接跨模块传递。
- **初值**：标量为 `0/false`，记录为 C 零初始化；自定义初值必须匹配类型，记录首版只允许零初始化。
- **更新**：节点成功完成后提交其所有 data 输出；失败时不提交临时输出，保留上次值。其他节点先前成功的输出不回滚。
- **新鲜度**：输出有独立的“本次 release 已更新”状态；初值可供 previous 读取，但不算 current 新值。
- **可观测**：默认 `observable: true`，仅代表生成稳定观测描述。目标尚未接入遥测时，UI 应显示“未连接”，不能伪造实时值。
- **只读**：算法输出、传感器输出不能通过 LiteTune 改写；在线可写参数使用独立 parameter 描述，见 §11.2。

### 6.2 落地策略（编译器决定，用户不可选）

```
第一阶段
    → 所有逻辑槽位生成 static 存储，优先保证正确性

后续优化：observable = false，且未被 previous/调试/状态引用
    且控制流分析证明每次读取前都在本次 release 成功写入
    且上次保留值对任何允许行为都不可见
    → 才可消除持久存储，降为局部变量

存在 previous 消费
    → 源值必须持久化；release 开始时另存一份只读历史快照
```

单消费者不是充分优化条件，多个消费者也不必天然分配多个槽位。优化开关不得改变执行计划、数值、错误路径和可观测结果；首版不实现该优化。

生成示例：

```c
/* 示例使用真实 C 标量 float；f32 是模型类型名，不假定存在 f32 typedef。 */
static float sensing_imu_value;

static efw_status_t task_control(void *ctx) {
    (void)ctx;
    sensing_imu_value = imu_read(&sensor_ctx);
    control_update(sensing_imu_value, &control_ctx);
    return EFW_OK;
}
```

此处是不会失败的 value 返回绑定示意；会失败的 status/out 绑定必须先写临时值、检查状态，再提交槽位。

### 6.3 previous 的精确定义

假设某输出初值为 0，生产者每次 release 加 1：

| release | release 开始时历史快照 | 生产者本次输出 | current 消费者读值 | previous 消费者读值 |
|---|---|---|---|---|
| 1 | 0 | 1 | 1 | 0 |
| 2 | 1 | 2 | 2 | 1 |
| 3：生产者所在分支未执行 | 2 | 不更新 | 不执行该消费者 | 2（若消费者被显式 event 触发） |

捕获发生在每个**所属任务 release 开始**，不是每次底层 Scheduler tick。previous 读取记录也必须复制，不能返回随后会被覆盖的借用地址。

### 6.4 话题（跨模块）

使用显式 `event.topic` / `event.publisher` / `event.subscriber`；编译器可以为**已经声明的** topic 生成固定存储与描述符，但不得偷偷创建模型中不存在的 topic。

| 模式 | 运行时落地 | 首版所有权 | 必填配置 |
|---|---|---|---|
| `latest` | `efw_mailbox_t` + 每个 subscriber 独立 reader | 一个 publisher，多个只读 subscriber | `name`、`payload_type` |
| `queue` | `efw_spsc_channel_t` | 一个 publisher、一个 subscriber | 另需 `queue_depth`、`overflow` |

- `latest` 不接受 `queue_depth/overflow`，被替换的更新允许合并，统计 missed/overwrite。
- `queue_depth` 范围为 1..256，并受目标 RAM 门禁约束；`overflow` 首版仅 `reject/drop_newest`。满时不覆盖旧消息，不提供会破坏 SPSC owner 规则的 `drop_oldest`。
- `reject`：保留队列，发布返回 `EFW_ERR_FULL`，按任务 callback failure policy 处理。
- `drop_newest`：丢弃本次消息、增加 drop 计数，发布节点完成但不能声称消息已送达。
- queue 广播、多发布者、ISR 直接发布蓝图 topic 暂不支持；报告 `EFW0340`，不能伪装成 latest 或改成共享读游标。
- 记录型 payload 的定义来自 `types[]`，不能在 publisher/topic/subscriber 三处重复维护 C 类型与转换函数。
- publisher 接收显式 data 输入并复制消息；不得硬编码 `RobotContext_Global()` 或 `robot_context.h`。
- subscriber 的 `poll` 必须由所属 `task.tick` 控制，单次 release 最多取一条 queue 消息或一份最新快照。
- 无新消息时 subscriber 不发 `out`，不更新输出的新鲜度；旧槽位仍可供显式 previous 路径使用。
- subscriber 在自身 release 开始阶段按节点 ID 排序读取，形成该 release 的输入快照；publisher 不同步调用 subscriber 或慢设备。
- 快照先进入本次 release 的私有 inbox，普通 DAG 中 poll step 才向图提交输出/令牌；清空新鲜度不能抹掉 inbox。queue 在快照阶段成功出队即视为消费，后续业务失败不自动重投，既不承诺 exactly-once 处理，也不能暗示自动重试。
- 同一 Scheduler tick 内，不同任务按稳定注册顺序运行；较晚任务可能读取较早任务刚发布的值。不同任务之间不承诺“全系统同时采样”。
- 缺少显式话题的跨模块连接报 `EFW0310`。自动修复只返回编辑建议，经用户确认后才更改模型。

根图路由必须与 `topic_ref` 一致：publisher 恰好对应一个 topic；subscriber 恰好对应一个 topic；禁止孤立路由、重复 publisher 和不完整的事件/载荷配对。无载荷 `void` topic 只连事件端口，底层可使用一个内部标记字节，但不得暴露为用户 data 槽位。

---

## 7. 执行时序

| 规则 | 定义 |
|---|---|
| 执行顺序 | 模块内即时依赖 DAG，Kahn 的就绪集合按节点 ID 字节序取最小值；邻接边按 `(source_id, source_port, target_id, target_port, link_id)` 排序 |
| 环检测 | 仅对即时依赖 DAG；普通 event/current data 的环报 `EFW0320`，附稳定环路路径 |
| 去重范围 | 每个节点每次所属任务 release 最多执行一次；不是全项目所有任务共享一个去重集合 |
| init 顺序 | module.init_after 的稳定拓扑序；模块内先 binding init，再 task.init DAG；失败中止启动，逆序清理成功实例 |
| 无抢占 | 一个 EFW Scheduler 执行上下文；任务 `budget_us/deadline_ms` 映射既有策略；返回后才能检测超时，不能中断卡死 C 函数 |
| tick 归属 | 模块最多一个周期 task；节点不得设置独立周期 |
| 首次 release | 使用已有 Scheduler 默认：配置时钟基准 + period；不在生成器添加立即补跑 |
| 确定性 | 规范化模型与所有编译依赖相同则生成物相同，见 §7.5 |

### 7.1 激活与数据依赖

1. `task.tick` 每次 release 发一个控制令牌；`task.init` 只在配置阶段执行一次。
2. 普通节点若 `run` 有显式 event 输入，则**只能**由该输入激活；data 边只提供数据与先后依赖。
3. 若 `run` 没有显式连接，则上游 current data 成功更新可激活该节点，保留同步数据管线的简洁性。
4. 所有必需 current 输入都必须本次成功更新，才能执行该节点。previous 输入不触发节点；常量/props 也不触发节点。
5. 不反向“拉起”生产者，不因缺少新值偷偷读取历史值。未满足条件的节点跳过，且不发 `done`。
6. 成功节点发 `done`；状态失败不发 `done`，后续处理见 §9.5。
7. 编译器应对不可达节点、没有激活来源、被互斥分支隔断的必需输入给出诊断；不能把结构合法等同于执行可达。

`sensor.value -> processor.in -> actuator.in` 自动传递激活的前提：sensor 有任务触发，后两者没有另接 `run`。若增加显式 `run`，必须按上述规则重新校验，不能同时拥有两种隐含调度解释。

### 7.2 分支与汇合

- `logic.if` 的 `condition` 是 `data/bool`，`run/true/false` 是 `event/void`。
- `condition` 必须满足声明的 current/previous 新鲜度；每次激活只选择一个出口。
- 分支必须在执行计划中保留为带 guard 的控制 region，不能把两条路径排成无条件调用列表。
- 一次 release 内两个不同条件的执行不能共享一份错误作用域的局部变量；必要时输出使用持久槽位和新鲜度位。
- 首版不做隐式普通 event 汇合；不同分支要回到普通节点时，需等待明确的 merge 节点实现。迁移器不得擅自复制有副作用节点。
- 增减 `period_ms` 只能改变调度参数，不能改变 region、分支互斥或绑定解析。

### 7.3 状态机 region

- `state.state`、`state.branch` 由 `props.machine` 组成同模块状态组；machine 名仅在所属模块内唯一，生成符号包含模块 ID。
- 每组恰好一个 `initial: true`；分支必须有明确的事件条件或显式默认路径，默认路径最多一条。
- `kind: transition` 支持 state.run → state.enter，或 state.run → branch.in → branch.true/false → state.enter。
- 多条转移竞争时通过终端 transition 边的 `priority`（数值越小越优先）排序，再按该 link ID 打破平局；编译报告必须显示实际优先顺序。
- 每个 module tick 在普通 DAG 前执行一次状态机 step；读取 release 开始时锁存的 pending 事件，最多提交一次迁移。目的状态的新转移留到下一次 release。
- 无事件的迁移为自动迁移；在其 priority 位置参与选择，不靠 JSON 顺序作为默认优先级。
- 状态事件首版是有界 pending 标志，同名重复事件可合并；要求保留次数的事件必须使用 queue topic，不宣称状态标志有排队能力。
- 事件注入和清理采用后端临界区：开始时取出 pending 到局部并清空共享 pending，step 后将未消费局部事件 OR 回共享 pending；不能在 step 结束直接清掉共享位而误删期间新到事件。成功迁移只消耗选中条件事件，其他事件保留。
- 状态迁移回环合法；普通调用环非法。首版不支持把普通 C 调用节点插入 transition 路径，也不暗示完整的 UML entry/exit action 支持。
- 尚未实现 state region 的编译器阶段必须拒绝状态节点，不能仅生成一个状态变量而省略行为。

### 7.4 任务 release 的固定阶段

```text
开始 release
  -> 读取本任务的离线生成参数（首版无在线提交）
  -> 捕获 previous 槽位、subscriber 输入、状态 pending 事件
  -> 清空本任务的新鲜度/执行标志，设置 task 控制令牌
  -> 状态机各 region 按 machine ID 执行一次
  -> 执行普通 DAG / guarded regions
  -> 记录有界状态并返回 efw_status_t
```

模块间通信不加入本模块即时 DAG。任务按完整 ID（`<module>/<task>`）排序注册；当前 Scheduler 的注册顺序决定同次 tick 内到期任务顺序，不另造运行时 priority 字段。错过 release 计数、不补跑历史周期、回绕比较与 SAFETY 升级均沿用既有 Scheduler。

### 7.5 可复现范围

- 输入集合：规范化 `efw.json`、索引所用源码内容摘要、有效注册表、编译器/schema/运行时 ABI 版本、平台 profile 内容、生成选项。
- `components/links/types` 按 ID 规范化；槽位覆盖按 `(owner.node, owner.port)`，参数映射按 param 位置规范化；JSON 对象键排序。实际 C 实参序列、记录字段顺序等具有语义的序列不能任意重排。
- `schedule.json`、IR 与 sourcemap 用稳定 ID 引用，不持久化会随数组重排改变的 JSON Pointer；诊断定位在当前输入的单独 SourceMap 中。
- 生成文本 UTF-8、LF、结尾一个换行；数字格式、include 排序、C 符号转义规则固定。
- C 符号采用固定前缀 + 转义后的 ID + 必要的稳定摘要，检测冲突；不能用 Python `hash()`。
- 不写绝对工作目录、时间戳、随机 UUID、机器名或当前 Git dirty 状态。
- 规范化的语义 hash 不含布局；文件 revision 是原始字节摘要，两者不能混用。
- 构建出的 ELF 逐字节可复现属于工具链配置门禁，不由“C 文本稳定”自动保证。

---

## 8. 持久化文件与模型 schema

| 文件 | 内容 | 入库 | 写入方 |
|---|---|---|---|
| `efw.json` | 源模型：组件、显式绑定、连线、槽位覆盖、消息类型、平台 | ✅ | 人 / 图形编辑器 |
| `layout.json` | x/y、折叠、当前层级、缩放 | ✅ | 编辑器自动 |
| `efw.lock` | 编译依赖版本/摘要、生成物摘要、生成所有权清单 | ✅ | 成功提交生成物时写入 |
| `generated/blueprint.ir.json` | 可审计解析 IR，无磁盘路径依赖 | 按工程策略 | 编译器 |
| `generated/schedule.json` | 任务、guard、执行顺序、通信、状态 region | 按工程策略 | 编译器 |
| `.efw/index/` | 源码索引缓存，可删除重建 | ❌ | source 子系统 |
| `.efw/transactions/` | 多文件提交恢复记录 | ❌ | 项目 I/O 层 |

`efw.json` 是输入源模型，IR 是解析后的编译产物，不再用同一个名词混指。根图 module/topic 已在 `components[]` 表达，**不再同时维护顶层 `modules[]/topics[]`**。

### 8.1 顶层字段

| 字段 | 必填 | 约束 |
|---|---|---|
| `version` | 是 | 整数常量 2 |
| `name` | 是 | `^[a-z][a-z0-9_]{0,23}$` |
| `tick_ms` | 是 | 基础 pump 周期，正整数；不表示每个组件都按此运行 |
| `platform` | 是 | `kind/profile`；导入工程保留源码、索引和 include roots 元数据 |
| `build` | 否 | Host 可使用规定默认值；导入 Keil 必须指定 configuration/compiler_id/project_file，详见 §23.5 |
| `components` | 是 | Component 数组，可为空以保存草稿；ID 全局唯一 |
| `links` | 是 | 两类连线，ID 全局唯一 |
| `slots` | 否 | 槽位覆盖；同一个 owner 只能出现一次 |
| `types` | 否 | 记录消息类型目录；ID 唯一 |
| `extensions` | 否 | 仅限有命名空间的非执行元数据，不进入调度语义 |

组件、连线、类型 ID 使用 `^[a-z][a-z0-9_]{0,63}$`；声明端口名使用同一规则。模块投影端口为编译器保留的合成名，允许上述前后缀组合到 96 字符，用户不能自行伪造。组件与连线分别在自己的命名空间唯一。所有周期/截止期需小于 `2^31` ms；任务周期必须是 `tick_ms` 的整数倍。

### 8.2 核心结构类型（由 schema 生成）

```ts
type ScalarType = 'bool' | 'i8' | 'u8' | 'i16' | 'u16' | 'i32' | 'u32' | 'f32';
type DataType = ScalarType | `record:${string}`;
type ScalarValue = number | boolean;
type ArgumentSource =
  | { kind: 'context' }
  | { kind: 'prop'; name: string }
  | { kind: 'port'; name: string }
  | { kind: 'output'; port: string };
type FunctionBinding = {
  function: string;
  args: { param: number; source: ArgumentSource }[];
  returns:
    | { kind: 'void' }
    | { kind: 'value'; port: string }
    | { kind: 'status' };
};
type Component = {
  id: string;
  type: string;
  label?: string;
  parent?: string;
  source_dir?: string;
  init_after?: string[];
  ports?: {
    inputs: { name: string; value_type: DataType; label?: string }[];
    outputs: { name: string; value_type: DataType; label?: string }[];
  };
  props?: Record<string, string | number | boolean>;
  bindings?: { init?: FunctionBinding; run: FunctionBinding; stop?: FunctionBinding };
  context?: {
    c_type: string;
    header: string;
    initial?: Record<string, ScalarValue>;
  };
  tuning?: Record<string, { writable: boolean; min?: number; max?: number }>;
};
type SlotOverride = {
  owner: PortRef;
  name?: string;
  initial?: ScalarValue;
  observable?: boolean;
};
type RecordType = {
  id: string;
  c_type: string;
  header: string;
};
type PlatformSpec = {
  kind: 'host' | 'stm32';
  profile: string;
  generator?: string;
  ioc?: string | null;
  keil_project?: string | null;
  device?: string;
  cube_version?: string;
  toolchain?: string;
  source_roots?: string[];
  scan_roots?: string[];
  include_roots?: string[];
};
type ProjectBuildSpec = {
  backend: 'host_cmake' | 'keil';
  compiler_id: string;
  configuration: string;
  defines?: Record<string, string>;
  extra_include_roots?: string[];
  project_file?: string;
};
type EfwModelV2 = {
  version: 2;
  name: string;
  tick_ms: number;
  platform: PlatformSpec;
  build?: ProjectBuildSpec;
  components: Component[];
  links: (ConnectionLink | TransitionLink)[];
  slots?: SlotOverride[];
  types?: RecordType[];
  extensions?: Record<string, unknown>;
};
```

这是结构概览，不取代正式 schema 的按组件角色约束：只有 module 可带 `source_dir/init_after`；只有适配件/预设可带 `bindings/context`；只有通用适配件可在实例声明 `ports`；只有声明参数的节点可带 `tuning`。预设的数据端口固定在描述符中。不得通过所有字段可选绕过这些约束。

`platform.profile` 是安装包内受支持的 profile ID，不是任意可执行文件或 Python 模块路径；不存在或尚未实现的 profile 返回能力诊断。

### 8.3 完整最小模型示例

```json
{
  "version": 2,
  "name": "sensor_demo",
  "tick_ms": 1,
  "platform": { "kind": "host", "profile": "host_default" },
  "components": [
    { "id": "sensing", "type": "module", "source_dir": "src/sensing" },
    {
      "id": "sample_tick", "type": "task.tick", "parent": "sensing",
      "props": { "period_ms": 10, "budget_us": 500, "deadline_ms": 10 }
    },
    {
      "id": "sensor",
      "type": "sensor.custom",
      "parent": "sensing",
      "bindings": {
        "run": {
          "function": "read_sensor", "args": [],
          "returns": { "kind": "value", "port": "value" }
        }
      }
    },
    {
      "id": "output", "type": "actuator.custom", "parent": "sensing",
      "bindings": {
        "run": {
          "function": "write_value",
          "args": [{ "param": 0, "source": { "kind": "port", "name": "in" } }],
          "returns": { "kind": "void" }
        }
      }
    }
  ],
  "links": [
    {
      "id": "l_tick_sensor", "kind": "connection", "channel": "event",
      "from": { "node": "sample_tick", "port": "tick" },
      "to": { "node": "sensor", "port": "run" }
    },
    {
      "id": "l_sensor_output", "kind": "connection", "channel": "data", "read": "current",
      "from": { "node": "sensor", "port": "value" },
      "to": { "node": "output", "port": "in" }
    }
  ],
  "slots": [{ "owner": { "node": "sensor", "port": "value" }, "observable": true }]
}
```

该例需要 `src/sensing/` 中存在已暴露且有定义的 `float read_sensor(void)`、`void write_value(float value)`。`host_default` 是拟新增的首个 profile，不是当前仓库已经提供的 profile。

Host 行为 fixture 使用确定性假的 read_sensor（每次返回 3.5）与记录调用的 write_value：虚拟时钟从配置基准 0 开始，推进到 9 ms 不应调用；到 10 ms 恰好读取/写入各一次，传值 3.5；到 20 ms 各累计两次。若一次推进直接从 20 ms 到 45 ms，按既有 Scheduler 只再执行一次并统计遗漏 release，不补跑两次。这比只断言生成 C 中出现两个函数名更能证明时序正确。

### 8.4 布局、锁文件与未知字段

`layout.json` 不参与检查和生成结果；缺失、过期节点条目或损坏时返回布局警告，语义编译仍可继续。编辑器不能默默覆盖损坏文件，应提示恢复/重建。

```json
{
  "version": 1,
  "nodes": {
    "sensor": { "x": 200, "y": 120, "collapsed": false }
  },
  "views": {
    "sensing": { "tx": 40, "ty": 20, "scale": 1 }
  }
}
```

`efw.lock` 顶层字段：`version: 1`、`schema_version: 2`、`compiler_version`、`runtime_abi`、`runtime_source_hash`、`effective_build_hash`、`input_fingerprint`、`registry_hash`、`profile_hash`、`sources`、`bindings`、`artifacts`。摘要统一完整 SHA-256；`sources/artifacts` 为项目相对路径到内容摘要的映射；绑定摘要记录规范化 C 签名，不序列化运行时指针/handle/epoch。artifacts 不包含 lock 自己，避免摘要自引用；lock_revision 是提交接口返回的文件 revision。锁文件不是第二份模型，过期时必须重新生成。

闭合 schema 对未知执行字段报 `EFW0102`；未知字段仍可随草稿保存，检查/生成失败。`extensions` 按 `组织.用途` 命名空间保留且不影响执行；不得把未知执行字段自动塞入 extensions。保存不得静默删除旧字段；旧模型迁移见 §12。

### 8.5 内置组件的首版属性与端口

以下是内置默认契约，不由绑定函数参数名推导。通用适配件的数据端口可按 §23.1 整组显式声明；其他节点及预设契约固定。数值字段均需 finite；枚举和范围由 descriptor/schema 共同验证。

| type | 允许的关键 props | 控制端口 | data 端口 |
|---|---|---|---|
| `module` | 无执行 props；source_dir/init_after 是节点字段 | 仅派生通信端口 | 仅派生通信端口 |
| `task.init` | 无 period/budget | 输出 init | 无 |
| `task.tick` | period_ms（默认 10）、deadline_ms、budget_us、criticality、overrun_policy、callback_failure_policy | 输出 tick | 无 |
| `sensor.custom` | 按描述符声明的静态/可调属性 | run 输入、done 输出 | value 输出 f32 |
| `processor.custom` | 同上 | run 输入、done 输出 | in 输入 f32、out 输出 f32 |
| `actuator.custom` | 同上 | run 输入、done 输出 | in 输入 f32 |
| `system.action` | 同上 | run 输入、done 输出 | 无 |
| `logic.if` | 无任意表达式 | run 输入、true/false 输出 | condition 输入 bool |
| `event.topic` | name、mode、payload_type、queue_depth?、overflow? | pub 输入、sub 输出 | 非 void 时 payload 输入/输出 |
| `event.publisher` | topic_ref | run 输入、done 输出 | 非 void 时 payload 输入 |
| `event.subscriber` | topic_ref | poll 输入、out 输出 | 非 void 时 payload 输出 |
| `state.state` | machine、initial（默认 false） | enter/run，仅用于 transition | 无 |
| `state.branch` | machine、true_event?、false_event? | in/true/false，仅用于 transition | 无 |

publisher 完成时，模块投影 `publish_<id>` 表示一次发布请求，subscriber 的投影表示对应 topic 路由身份；这些投影不是额外的本地函数节点。v1 的 publisher.in/out 名称在迁移时显式转换为 v2 run/done，不让 UI 同时支持两套名字。

topic 的 `mode` 必填为 latest/queue，`payload_type` 为 void 或 DataType；`name` 非空且全项目唯一。publisher/subscriber 的载荷类型由 topic_ref 唯一解析，禁止重复配置 payload_type。subscriber.poll 必须直接连接所属 task.tick.tick，保证快照阶段可确定；不允许挂在条件分支中再回头读取已变化的 mailbox。

状态 branch 的 true_event/false_event 为合法事件 ID，至少一个非空；某一出口省略事件时该出口是默认路径，两者均省略非法。事件身份为 `<module>/<machine>/<event>`，不复用无关 topic 的字符串名字。首版没有输入状态回调端口，state.run 仅表示状态迁移起点，不当作普通 DAG 的调用令牌。

adapter 的 run 是否必需连接取决于 §7.1 的显式 event/隐式数据激活规则；声明的 data 输入均必需连接。适配件实例可声明标量/记录端口，不得改变 run/done 控制端口；预设若需其他契约，应新建预设 ID，不原地改已有契约。

---

## 9. 绑定机制

### 9.1 定义与实例分离

- 注册表的 `binding_contract` 声明允许的阶段、端口类型、context 与返回模式；不存项目函数名。
- 实例的 `bindings.init/run/stop` 保存函数名与显式映射，不再在 `props.read_fn/run_fn/write_fn` 隐藏绑定。
- 适配件的 `run` 必填，`init/stop` 可选；预设继承这一要求。
- `init/stop` 只允许 context/prop 参数和 void/status 返回，不能依赖运行期 data 输入。
- 绑定函数必须有可链接定义、符合源码作用域并带 `@efw.function`；不能只找到声明就宣称可生成。
- `static`、varargs、函数指针参数、无法解析的 typedef/条件编译歧义均拒绝。解析器回退只是索引能力，不能伪造“签名已验证”。
- binding init 是实例的配置钩子；task.init 链中的 `system.action.bindings.run` 是显式启动业务步骤，两者不是同一槽位，不重复调用。全部静态存储/通信先 prepare，应用完成 handle 绑定后，再按 module.init_after 顺序执行各模块 binding init 与 task.init；成功实例只入清理栈一次，完整顺序写入 plan。
- publisher/subscriber 不允许归属 task.init：现有 Mailbox/SPSC 的运行期读写要求 RUNNING，不能在 CONFIGURING 中偷偷发布消息。启动数据通过槽位初值或明确的 init 输出提供。

### 9.2 参数映射（显式，不靠名字）

```json
{
  "function": "imu_sample",
  "args": [
    { "param": 0, "source": { "kind": "context" } },
    { "param": 1, "source": { "kind": "prop", "name": "threshold" } },
    { "param": 2, "source": { "kind": "output", "port": "value" } }
  ],
  "returns": { "kind": "status" }
}
```

对应 `efw_status_t imu_sample(ImuContext *ctx, float limit, float *result)`。端口 `value` 与 C 参数 `result` 不必同名；property `threshold` 与 C 参数 `limit` 也不必同名。

`param` 是零起始参数位置；所有 C 参数恰好映射一次，生成器按**C 声明顺序**拼接实参，不按 `args` JSON 顺序。参数重命名不改变映射；参数增删/换位必须重新检查，并更新锁文件签名摘要。

| source.kind | 参数要求 | 生成行为 |
|---|---|---|
| `context` | 与实例 context 相容的记录指针 | 传每实例静态 context 地址 |
| `prop` | 精确匹配的标量，来自有效 props/参数定义 | 传常量或独立运行参数值 |
| `port` | 标量按值，记录首版仅 `const T *` | 读取绑定输入；借用地址只在调用期间有效 |
| `output` | 对应 data 输出类型的可写指针 | 传本次调用临时变量地址，成功后提交 |

禁止传入任意 C 表达式、include 片段或函数体。context、record、header 都必须从安全项目路径和已解析类型验证，不能拼接不受约束的文本进 C。

### 9.3 返回约定与上下文

| returns.kind | C 返回 | 失败能力 | 输出处理 |
|---|---|---|---|
| `void` | `void` | 无法报告业务错误 | 可通过 output 参数产生值；文档明确无法判断硬件失败 |
| `value` | 一个匹配的 data 类型 | 无法报告业务错误 | 返回值写指定端口；不得同时用 output 映射写同一端口 |
| `status` | 已确认的 `efw_status_t` | 非 `EFW_OK` 表示失败 | 所有 output 临时值只在成功后提交 |

每个声明的 data 输出必须恰好有一个写入来源。不能把普通 `int` 返回值当作状态码，不能把 `efw_status_t` 当作传感器数值。

context 为每实例独立静态对象，在 CONFIGURING 零初始化并应用 `context.initial` 的已验证标量字段。指针字段、任意初始化表达式和共享 context 注入不在首版范围。`init` 成功后持久到 stop；实例不可保存调用栈临时地址。`context.initial` 的字段存在性、标量类型与整数范围由工具链 verified 的 struct 字段事实校验；缺少字段事实时报 EFW0211，不按变量名猜测。

原有 `source.property.set` 是显式修改用户源码的功能，不等同于蓝图运行参数；本次不把源码字面量自动搬到 props 或在线调参，迁移必须检查其所有权。

### 9.4 校验时机

| 时机 | 校验内容 | 失败表现 |
|---|---|---|
| 编辑时 | 基于最新解析结果提示候选与连接错误 | 不自行确定执行语义 |
| 保存时 | 合法 JSON 对象、路径、revision、文件所有权 | 允许业务/schema 未完成的草稿；保存后分析 |
| 检查时 | schema、注册表、函数/类型、全图、能力、执行计划 | 返回结构化诊断；不写文件 |
| 生成时 | 使用同一检查入口且基于新鲜源码快照 | 有 error 则 `ok:false`，不返回部分文件/token |
| 运行时 | I/O 状态、消息满/空、截止期、预算、参数范围 | 返回既有 EFW 状态码，由所属 fault policy 处理 |

### 9.5 失败与 stop 生命周期

- run 失败：本节点输出保留旧值、不发 done，立即终止本次 task callback；返回原状态，由 Scheduler 决定 record/pause/fail tick。
- 即便 Scheduler 配置为 `record`，也不继续执行当前链路中未执行的节点；该策略只决定 Scheduler 如何处理任务结果。
- init 失败：不冻结、不启动；对已成功初始化的实例按反序调用 stop。失败实例自身的部分初始化由该 init 实现自行清理。
- stop 在正常停机、启动回滚和受控故障停机时调用，按成功初始化顺序逆序；同一生命周期每实例最多一次自动 stop。stop 失败继续清理其他实例并记录首个错误及有界失败明细。
- 无 init 的实例在初值设置完成后视作已初始化；若声明 stop，也纳入逆序清理。
- ISR、Scheduler fault callback 或卡死任务中不直接执行任意 stop；先走既有有界 safe-state/watchdog，控制面在可取得 owner 的安全上下文执行清理。
- `SAFE_STOP` 的 HAL 命令屏障仍生效，stop 不享有绕过屏障的权限；危险输出关闭由平台 safe-state 保证。
- run/init 的错误可触发故障动作；stop 本身不能替代硬件 fail-safe，也不能承诺强行终止不返回的 C 函数。

---

## 10. 注册表组织

```text
component_registry/
├── structural/            # A 类描述
├── primitives/            # B 类描述，语义在编译器中
├── native/                # E 类描述，平台适配在编译器/运行时中
├── algorithms/            # F 类描述，关联 EFW 算法
└── drivers/               # C / D 类：一组件一文件
    ├── sensor.custom.json
    ├── sensor.imu.json
    ├── actuator.motor.json
    └── ...
```

规则：

- 合并为一份有效内存注册表，对外返回 `registry_hash`；前端不得通过静态打包的另一份数据解释工程扩展。
- `extends` 和 `native` 互斥；内置 structural/primitive/algorithm 可以使用固定 `implementation` 标识，但该标识不是可执行模块路径。
- 项目级目录为 `.efw/components/*.json`，只允许以新 ID 继承允许的 adapter/preset，不允许覆盖内置同名 ID。
- 有效注册表按组件 ID 排序；未知基类、继承环、重复 ID、非法覆盖均报错。
- 预设可以在通用 adapter 基类允许的范围内固定一套 data ports，之后派生预设只能调整 label、props 默认值、UI 分类和可选端口可见性；不能改固定端口 ID/方向/类型、必需参数、返回模式或执行语义。
- 声明新 data 端口组合不需要新执行语义；新增控制端口或算法执行语义仍需受审查的内置 implementation。所有预设绑定与通用适配件使用同一验证器。
- 每个端口在同一方向内 name 唯一；label 不参与类型兼容。原语的所有必需端口不能裁剪。
- 注册表 hash 包含解析后的继承结果及内置实现版本，不依赖文件枚举顺序。

### 10.1 描述符最小示例

```json
{
  "version": 1,
  "id": "sensor.custom",
  "role": "adapter",
  "label": "标量传感器",
  "category": "输入设备",
  "inputs": [{ "name": "run", "channel": "event", "value_type": "void" }],
  "outputs": [
    { "name": "done", "channel": "event", "value_type": "void" },
    { "name": "value", "channel": "data", "value_type": "f32" }
  ],
  "props": [],
  "port_policy": "instance_data",
  "binding_contract": {
    "run_required": true,
    "init_optional": true,
    "stop_optional": true,
    "run_returns": ["void", "value", "status"],
    "context_allowed": true
  }
}
```

最小 fixture 使用默认 f32 端口；通用适配件支持显式多标量/记录端口，受实现能力门禁控制。不再直接把 C 参数名变成持久端口 ID，也不能把 v1 非 f32 类型强制转为 f32。

---

## 11. 代码生成、L2 与 C 运行时适配

### 11.1 算法节点

| 节点 | 属性/输入 | 生成策略与数值契约 |
|---|---|---|
| `control.pid` | setpoint/feedback；kp/ki/kd、积分和输出限幅 | 调用 `efw_pid_run()`；dt 默认所属任务周期换算秒，明确是否启用抗饱和与前馈 |
| `filter.lowpass` | sample；alpha | 调用 `efw_low_pass_run()`；`0 < alpha <= 1`，首样本初始化行为沿用运行时 |
| `math.clamp` | value；min/max | 固定小函数或内联，要求 min <= max，等值时输出该边界 |
| `math.ramp` | target；速率/步长 | 优先适配 `efw_ramp_run()`，实际单位、复位和饱和行为与其接口确认后发布 |
| `math.rate_limit` | value；max_delta | 保留前次输出，限制每次 release 的最大变化；与 ramp 的重叠需先评审 |

PID/lowpass/ramp 的现有 C 实现是复用基础，不代表这些蓝图节点已经接通。每个节点发布前需有：端口、单位、初值、复位方式、finite/溢出规则、错误码、最小数值测试。

不同时暴露互相矛盾的 `alpha` 与 `cutoff_hz/sample_hz`。首版 lowpass 用 alpha；以后若提供截止频率预设，必须写清换算公式、采样周期来源及范围。所有算法参数和输入拒绝 NaN/Infinity；不能因 C 浮点比较失效静默接受。

### 11.2 参数与观测接口

| 对象 | ID | 默认访问 | 修改入口 |
|---|---|---|---|
| 输出槽位 | `slot/<node>/<port>` | 只读 | 仅生成的生产者写入 |
| 算法/适配参数 | `param/<node>/<property>` | 只读 | 实例 tuning 显式授权后，staging → 安全周期提交 |
| 内部算法状态/context | 内部符号 | 不公开写入 | 算法/生命周期拥有者 |

registry 的 parameter 定义必须包含 `value_type/default/min/max/unit`（不适用项可省略）；实例 tuning 只能收窄范围，不能扩大 registry 约束，也不能把不允许调参的 property 变成可写。

首版确定为**只读观测、参数离线配置**；`tuning.writable=true` 报 `EFW0340`。保留 tuning 结构是为了校验明确拒绝，不代表在线写入已支持。

现有 `efw_debug_litetune_sync_all()` 会在一个全局安全周期提交 staging，它没有每任务批次 ID 和“实际生效”确认，不能直接等同于本文原先设想的多参数事务。M6 在线写入必须另行扩展并通过 §24 的门禁；不得提前宣称批次原子、逐任务提交或跨任务全局一致。

- 不改 LiteTune 0.5.0 帧格式；首版适配只读注册、镜像身份与标量快照，具体边界见 §23.7。
- 参数当前值来自已生成配置；改变值重新生成/构建。周期、端口、topic 深度、C 类型始终不是在线参数。
- 未启用 LiteTune 时可查看生成描述符，但 UI 明确显示未连接/只读；不会调用占位写入 API。

### 11.3 文件所有权

```text
generated/                # 只更新 efw.lock 声明为工具所有的文件
  efw_generated.h         # 稳定的生成入口
  efw_app.c               # 生命周期、绑定、任务函数与描述符
  efw_slots.c             # 持久槽位与只读观测元数据
  efw_slots.h
  efw_topics.c            # 固定存储 Mailbox/SPSC 与端点适配
  blueprint.ir.json
  schedule.json
  observables.json         # 只读观测点、传输别名和镜像配置身份
  sourcemap.json          # C 文件/行区间到稳定 node/port/link ID
  CMakeLists.txt          # 仅 Host profile；STM32 不覆盖 CubeMX/Keil 工程
  efw_host_main.c         # 仅 Host 且用户没有 main()；提供默认入口
src/                      # 用户区，生成器永不触碰
board/                    # 用户区，生成器永不触碰
Core/                     # 导入 STM32 工程时仍归用户/CubeMX
```

C 文件首行 `/* AUTO-GENERATED. DO NOT EDIT. */`；JSON 不加非法注释，其生成身份与摘要由锁文件记录。不在自动生成文件中放 `EFW USER` 可编辑块，用户扩展放用户目录。

过期文件只能从上一份 lock 的 artifact 清单识别；删除前确认路径安全、文件仍等于旧摘要。未知文件、手改且不匹配旧摘要的文件报冲突，不清空整个 generated 目录。检查现有 main/runtime 包装入口后再迁移，不自动重写用户 `main.c` 或工程源文件列表。

### 11.4 当前已有的 C 接口

以下接口可在现有头文件找到，v2 复用其契约：

```c
/* efw/core/scheduler.h */
typedef efw_status_t (*efw_task_fn_t)(void *ctx);
efw_status_t efw_scheduler_register_descriptor(
    const efw_scheduler_task_descriptor_t *task);
efw_status_t efw_scheduler_unregister(const char *name);
efw_status_t efw_scheduler_tick(uint32_t elapsed_ms);

/* efw/core/mailbox.h */
efw_status_t efw_mailbox_publish_owned(
    efw_mailbox_t *mailbox, const void *publisher_owner,
    const void *data, uint16_t data_size, uint32_t timestamp_ms);
efw_status_t efw_mailbox_read_new_owned(
    const efw_mailbox_t *mailbox, efw_mailbox_reader_t *reader,
    const void *consumer_owner, void *out_data,
    uint16_t out_size, uint32_t *out_timestamp_ms);

/* efw/core/channel.h */
efw_status_t efw_spsc_channel_push_owned(
    efw_spsc_channel_t *channel, const void *producer_owner,
    const void *data, uint32_t data_size);
efw_status_t efw_spsc_channel_pop_owned(
    efw_spsc_channel_t *channel, const void *consumer_owner,
    void *out_data, uint32_t out_size);
```

对应 `_init_owned()`、reader 初始化和生命周期检查也必须使用，不能只摘出 publish/pop 而遗漏 owner 和存储初始化。所有 buffer、token、任务名称、context 均为生成静态区，至少保持至注销完成；numeric handle 不入库，新 `efw_init()` epoch 必须重新解析。

**现有适配缺口：**

1. `efw_app_generated_runtime_t.init` 返回 `void`，不能传播 v2 init 失败；不把它强行 cast 成 status callback，也不静默改变公共 typedef。
2. `efw_app_generated_topic_publish()` 转发同步 Event，不是 Mailbox/SPSC；不能用它实现异步 topic 然后声称隔离了慢订阅者。
3. 旧 `efw_component_tick()` 中的 `HAL_GetTick()` 周期检查是兼容路径；v2 不同时注册 canonical task 又调用旧 pump。

v2 首版通过**生成区的显式适配函数**接入既有状态返回的 App 配置阶段与 Scheduler；若后续确需新公共 runtime ABI，另立变更，不藏在本次文档重构中。

### 11.5 拟生成的应用入口

下列函数只出现在目标工程的 `generated/efw_generated.h`，不是已存在的框架 API：

```c
#ifndef EFW_GENERATED_H
#define EFW_GENERATED_H
#include "efw/app/runtime.h"
#include "efw/core/task.h"

/* 调用 App Runtime prepare，再准备固定存储、context 初值和通信。 */
efw_status_t efw_generated_prepare(efw_app_step_fn_t platform_init);

/* prepare 与 BSP 初始化完成后；执行用户 init、按 App Runtime 事务注册任务。 */
efw_status_t efw_generated_configure(void);

/* CONFIGURING → FROZEN → RUNNING；已 RUNNING 时幂等返回 EFW_OK。 */
efw_status_t efw_generated_start(void);

/* App Runtime 的唯一 tick 入口；只在 RUNNING 中派发任务。 */
efw_status_t efw_generated_step(void);

/* 调用方先进入 MAINTENANCE；App Runtime 逆序注销任务并进入 SAFE_STOP。 */
efw_status_t efw_generated_shutdown(void);

/* 生成输入的稳定摘要；不是运行期 manifest。 */
const char *efw_generated_input_fingerprint(void);

/* 仅启用 state_regions 时生成；task/control-plane 上下文，RUNNING 中调用。 */
efw_status_t efw_generated_state_post(uint16_t machine_index, uint16_t event_index);

#endif
```

- 应用启动顺序：`efw_generated_prepare(platform_init)`（内部 App Runtime 执行 `efw_init` + platform init）→ BSP 初始化 → configure → start → `efw_generated_step()`。
- configure 按 module.init_after 顺序执行各模块 binding init 与 task.init，最后通过 `efw_app_add_task()` 注册全部 descriptor。任一步失败，`efw_app_remove_task()` 注销本次任务并逆序 stop；不留下半注册模块。
- App Runtime 拥有 descriptor 生命周期；`efw_app_stop()` 在 MAINTENANCE/SAFE_STOP 逆序注销剩余任务。生成代码不直接调用 `efw_scheduler_*`，也不包含 `internal/scheduler.h`。
- canonical config 字段使用既有 `period_ms/deadline_ms/budget_us/criticality/overrun_policy/callback_failure_policy`；省略值明确为：deadline=period，budget=period×1000，criticality=normal，overrun=record，callback_failure=fail_tick。
- schema 使用字符串枚举 `best_effort/normal/safety`、`record/skip_next/fail_tick`、`fail_tick/pause_task/record`，生成器显式映射 C 枚举，不持久化枚举整数。
- 有效 budget 必须适合 `uint32_t`；默认换算溢出时检查失败，不能截断。
- 生成器不输出 runtime manifest；`schedule.json` 是可审计计划元数据，不是 EFW 运行期读取的第三份任务表。
- 在合法 CONFIGURING 上下文中，同 epoch 的重复 configure 返回 `EFW_ERR_ALREADY_EXISTS`；启动失败后禁止本 epoch 重新 configure，必须清理并开始新 epoch。`efw_generated_start()` 在已 RUNNING 时幂等；shutdown 在 RUNNING 中返回 `EFW_ERR_INVALID_STATE` 且保留注册标志，调用方进入 MAINTENANCE 后可重试。
- shutdown 前由应用进入可维护边界并阻止新的 tick，若执行 owner 不可用则拒绝，不与正在运行的任务并发清理。
- reset/new epoch 丢弃旧注册缓存，不在重置后的框架上注销陈旧 handle；应用必须保证重置前任务已静止。
- state_post 使用生成头文件中的枚举索引和受边界检查的静态表，成功仅置 pending 位，不立即迁移。未知索引返回 `EFW_ERR_RANGE`，错误生命周期/ISR 返回 `EFW_ERR_INVALID_STATE`；首版不提供 ISR 注入。索引只对当前 input_fingerprint 有效，控制面不能跨镜像复用。

### 11.6 资源报告

编译报告列出槽位、previous 副本、context、topic buffer/reader、参数 staging、任务数量。已知标量可精确计数；记录对齐与 `sizeof` 在未掌握目标 ABI 前标记 unknown，不能拿 Host 大小冒充 MCU 大小。目标编译后从 ELF/MAP 补充实际 RAM/Flash，并按 profile 门禁验收。

---

## 12. 迁移（v1 → v2）

迁移是一次显式、有报告、可恢复的操作，不是 `open_project()` 的副作用。

### 12.1 两阶段迁移

```text
efw migrate <project> --dry-run --json
  -> 读取原模型/源码快照
  -> 生成候选 efw.json、layout.json、待办与调度差异
  -> 不改任何项目文件

efw migrate <project> --apply --token <dry-run-token> --operation-id <id>
  -> 比对原快照
  -> 创建原文件备份与恢复记录
  -> 提交候选模型和布局
  -> 返回检查结果，不自动生成/构建/烧录
```

token 覆盖原模型、绑定所需源码与注册表；与生成 token 是不同操作域，不能互换。apply 不支持绕过 blocker 的 `--force`。迁移后的 `efw check` 无 error 才能宣称迁移成功；失败原工程保持原样。

### 12.2 转换规则

| v1 数据 | v2 操作 | 禁止事项 |
|---|---|---|
| `x/y` | 移到 layout.nodes，以组件 ID 关联 | 不改变负坐标，不凭空丢弃布局 |
| 字符串端点 `a.b` | 解析为对象；按规范化端点/边种类生成稳定 link ID | 不使用数组下标/随机 UUID 作迁移 ID |
| `read_fn/run_fn/write_fn` | 生成 `bindings.run`，按真实 C 参数位置映射 | 不假设旧端口一定等于 C 参数名 |
| context 参数 | 解析为独立 context 描述并校验初值 | 不复制任意全局指针或用户 C 表达式 |
| 动态 C 端口 | 生成显式 data ports 与参数位置映射，或选固定 preset | 不改变类型；有歧义时阻止迁移 |
| 根图 task/函数 | 在不改变时序的前提下包装为一个 module，保留原组件 ID | 包装会产生跨模块引用时不静默修补 |
| 模块嵌套 | 给出人工拆分建议，作为 blocker | 不直接 flatten 后声称行为等价 |
| topic 名与重复载荷字段 | 映射为单一 event.topic、types 与 topic_ref | 记录契约矛盾或转换函数有业务副作用时不删掉 |
| state 节点路径 | 转为 transition 边和明确优先级 | 不把正常回环报成普通 DAG 环 |
| 旧 flows/signals/events/machines | 实际使用的逐项语义转换；无法等价转换则 blocker | **不能直接删除非空旧字段** |

空旧字段可删除；非空旧字段必须在报告中逐项给出转换映射。特别是旧 `machines[]` 仍被现有生成器读取，不能因为 UI 标记 legacy 就当作无效数据。

bindings.init/stop 只在有明确旧生命周期来源时转换，不能凭函数名相似自动绑定。旧初始化模块中的安全调用顺序由显式 event 链保留。

### 12.3 安全与幂等

- 原文件备份放 `.efw/backups/<原始快照摘要>/`，包含原相对路径和完整字节，不覆盖已有不同备份。
- 新旧模型时序、旧生成入口和目标工程文件列表差异必须输出；涉及用户 main/Keil/CMake 的修改只作建议，不自动提交。
- 已是合法 v2 时返回 `changed:false`；重复执行不更换 ID，不重复包 module，不重复备份。
- 迁移不调用生成器修改 checked-in generated 成品；后续生成仍需独立预览确认。
- 工程清单以实际发现的 `examples/**/efw.json` 加外部指定样本为准，不硬编码“5 个 demo”。无 efw.json 的 G431 命令工程只能作为运行时/HIL 样本，不能伪计为蓝图迁移成功。

**实现状态（2026-11-17）**：`efw_studio/migration/apply.py` 已实现 `--apply --token --operation-id`：

- token 覆盖模型、源码、注册表、context、有效构建上下文与工具链；apply 必须重复相同参数；
- 原文件与既有 `layout.json` 备份到 `.efw/backups/<original-digest>/`，含 manifest 与原字节；同摘要复用，不同内容拒绝覆盖；
- 原子写 `efw.json`/`layout.json`，随后重新 `load_snapshot + check_project`；写盘或检查失败时按原字节恢复，原本不存在的 `layout.json` 删除；
- 完成后写 `.efw/migrations/<operation-id>.json`；相同 token/operation-id 返回 `already-applied`，v2 工程返回 `noop`；token 冲突、operation 冲突、`.efw/migrate.lock` 占用均不写盘；
- apply 不生成、不构建、不烧录；真实样本副本验收见 `tests/compiler/test_migration_apply.py`。

---

## 13. 验证契约

### Intent（意图）

蓝图模型成为唯一事实来源；数据可保留、可观测；生成可复现；错误可定位。

### Verification（验证）

| 层 | 用例 | 通过标准 |
|---|---|---|
| Schema/类型测试 | 正反例、未知字段、TS/Python 生成类型 | 同一 fixture 的结构判定一致，类型生成可重复 |
| 契约测试 | 端口、类型、绑定、作用域、能力与错误码 | 返回指定 code、定位 ID 和 JSON Pointer |
| Golden 测试 | `tests/golden/<case>/input/` 与 `expected/` | 全部受管理产物逐字节一致，不只比一段 C |
| 确定性测试 | 重排集合数组/JSON 键、更换工作路径、不同 Python hash seed | IR、schedule、C、lock 的语义产物摘要不变 |
| 迁移测试 | 实际工程清单、legacy 非空样本、重复迁移 | 等价样本全绿；不支持样本不写盘且报告 blocker |
| 运行时测试 | Host 编译生成 C，注入时钟/输入/错误 | 调用次数、顺序、分支、槽位和消息与计划一致 |
| 事务测试 | stale preview、写入失败、进程中断与恢复 | 不误覆盖用户文件，不运行混合代产物 |
| 实机测试 | 受保护 manifest、烧录、SWD、UART、时序 | 明确当前镜像身份与硬件限制，不用 Host 冒充目标证据 |

### 13.1 必须新增的回归样本

1. **分支路径一致性**：同图 task 显式周期/使用默认周期时，true/false 仅一条执行；周期变化不改变分支语义。
2. **非法图拒绝生成**：缺函数、缺输入、未知端口、环路都返回无 artifact/token 的失败结果。
3. **fan-out**：一个生产者、多个消费者，只调用一次、只拥有一个槽位；删除一个消费者不改槽位 ID。
4. **current/previous**：首周期、分支跳过、生产者失败、不同 release 的精确值与新鲜度。
5. **多输入**：生产者顺序不依赖数组；输入缺少本次新值时不以旧值误执行。
6. **topic latest**：一个发布者、多个 reader；独立游标，无新数据不触发，发布栈不调用慢消费者。
7. **topic queue**：FIFO、容量 1/3/256、reject/drop_newest、固定存储、禁止多 publisher/subscriber 和 ISR 路径。
8. **状态机**：合法回环、state.enter 多前驱、同周期只迁移一次、同时事件的稳定优先级、step 期间新事件不丢失。
9. **绑定**：C 参数改名不影响端口；参数换位会检查；status 失败不提交部分输出；context 每实例独立。
10. **生命周期**：init 失败清理、部分任务注册失败回滚、stop 失败仍清理、重复 configure/shutdown、新 epoch 不复用旧 handle。
11. **源码快照**：增删源码、header、registry/profile 变化后旧 token 拒绝；仅拖动布局不使编译结果过期。
12. **参数安全**：首版在线写入能力关闭，tuning.writable=true 明确拒绝；M6 扩展前再加入 staging/批次/生效确认测试，不能以现有单参数测试替代。
13. **内存与所有权**：previous 记录真复制，topic 不保留调用栈指针，未识别 ABI 的 record 大小不伪报。

Golden 更新只是审查手段；行为测试必须独立验证真实执行，不能把错误实现的当前输出直接接纳为新 golden。

### Governance（治理）

- 契约文档变更需与 schema 变更同一次提交。
- 生成器改动必须同时更新 golden 用例。
- `efw check` 无 error 是生成前置条件，**不是整个重构完成的充分条件**；还必须通过当前里程碑的行为/构建/迁移门禁。
- 不接受“先合并再补测试”。
- 当前阅读基线（2026-11-13）：86 个 Python 测试与 TypeScript 类型检查通过；已发现缺失分支等语义覆盖，基线全绿不能证明 v2 已完成。Python 测试另有子进程流未关闭 ResourceWarning，归入基础设施清理，不混作编译语义已解决。

---

## 14. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 一次性迁移破坏 demo | 迁移后无项目可跑 | 迁移测试覆盖全部 demo，先跑通再删 v1 路径 |
| 槽位默认全量生成，RAM 上升 | 小容量芯片放不下 | 编译器内联策略 + 生成报告显示槽位内存占用 |
| L2 算法节点语义分歧 | 生成结果与用户预期不符 | 每个算法节点配数值测试（含边界） |
| 拓扑排序与既有 demo 行为不一致 | 输出时序变化 | 迁移后对比 schedule.json 与运行结果 |
| 两层限制挡住真实需求 | 用户要求三层 | 先观察；如确有需求，用节点类型（状态机）而非加层级 |
| 默认 current 自动激活与显式 event 规则不清 | 分支跳过或重复执行 | 用 §7 的唯一激活规则和 executable fixture 固定行为 |
| 旧 void init 无法报告失败 | 启动失败却进入 RUNNING | 生成 status 配置入口，保留旧 ABI，禁止 cast |
| 把同步 Event 当异步 topic | 慢设备阻塞发布任务 | Mailbox/SPSC 适配与调用栈测试 |
| 多文件原子性被夸大 | 新 lock 配旧代码或语义/布局混代 | staging、项目写锁、恢复日志、lock 最后提交、构建校验 |
| 文档接口领先实现 | UI 调用不存在的方法 | 版本/能力发现，不支持明确报错；阶段完成再发布能力 |
| 记录 ABI/内存估算不可靠 | 小芯片溢出或错误复制 | 目标编译 sizeof/static assert、MAP 门禁，未知明确标注 |

---

## 15. 已确定决策与验证门禁

### 15.1 已确定的首版边界

| 议题 | 已确定选择 | 依据 |
|---|---|---|
| stop 范围 | 正常停机、启动回滚、可控故障清理均覆盖 | 统一生命周期；硬安全仍归平台 |
| 未知字段 | 保存保留；检查拒绝未知执行字段；extensions 仅非执行 | 可恢复草稿，不静默丢数据 |
| 槽位命名 | ID 固定，观测名全项目唯一 | 稳定波形/调参索引，避免歧义 |
| 任务归属 | 模块最多一个 tick，无节点级 period | 限制调度复杂度，多周期显式拆模块 |
| 两层定义 | 根协调图 + 模块内部，无嵌套 module | 消除“模块本身两层还是整个画布两层”的歧义 |
| 跨周期反馈 | 显式 previous 读取模式 | 不把持久化误当成调度延迟 |
| queue 范围 | SPSC，reject/drop_newest | 不假造广播、多生产者或不安全 drop_oldest |
| 源码绑定 | 实例 bindings 与 props 分离，按参数位置映射 | 显式契约、不依赖 C 参数名字 |
| L3 | 本版不实现、不留未定义执行字段 | 避免先欠一套表达式安全/类型系统 |
| 通用端口 | 显式 data ports，预设冻结，run/done 固定 | 兼顾真实 C 形态与稳定端口身份 |
| 源码可信度 | 真实编译上下文预处理 + AST，失败不降级 | 不把 regex 命中当作可生成证明 |
| 初始化 | 显式 init_after + prepare/bind/configure | 不用字母顺序冒充设备依赖 |
| 在线参数 | 首版只读，在线事务独立延期 | 不夸大当前 LiteTune 的能力 |
| 文件提交 | operation_id、持久结果、幂等重放 | 超时后能确认是否已提交 |
| 循环 | 周期循环用 tick，迭代循环下沉到 F 类算法节点，图内不画回边 | 保持 DAG 与确定性；图内迭代列入 §15.3 |

### 15.2 选择已定、尚需取得的实现证据

- component_binding_demo 的 raw/value 端口在迁移时显式声明并保留 ID，绑定使用参数位置；F103 的 void 更新绑定可用零 data 端口表达。两者仍需迁移 fixture 验证。
- 状态 region 的计划结构、优先级与 pending 规则已定；需要 Host 行为样例证明实现一致，不再由实现者自由选择规则。
- 源码验证路径已定；STM32/Keil 某一 TU 无法被目标上下文证明时阻止绑定生成，待增加受测试后端，不能由用户勾选“信任 regex”。
- schema 工具类别与输出格式已定；具体兼容补丁版本需在 M1 安装测试后锁定，见 §24。

以上是验收门禁，不是尚未选择的架构分支；不妨碍先实现 Host 最小闭环，相应门禁未过则能力保持关闭。

### 15.3 后续独立设计

通用 merge/selector、queue 广播、多发布者、ISR topic、异步适配件、多任务模块、L3、跨设备消息编码、热更新、复杂共享 context、图内计数迭代（`logic.loop`：计数上限 + 迭代体 region）。新增时必须增加版本/能力与契约测试，不能用 `extensions` 偷渡执行语义。

---

## 16. 落地阶段

| 阶段 | 产出 | 完成标志 |
|---|---|---|
| M0 | 本设计评审、当前行为回归与工程清单 | 缺分支/静默生成有失败测试；保护用户未提交修改；不声称 v2 生效 |
| M1 | schema、类型生成、源码快照、统一 Diagnostic/ResolvedGraph | 结构正反例一致，解析端口可返回给 UI，不引入新生成路径 |
| M2 | 标量绑定、静态槽位、单 task 执行计划、Host codegen、check/generate CLI | §8.3 从模型到 C 到真实 Host 行为完整通过，非法图零产物 |
| M3 | guarded 分支、previous、latest/queue、状态机 region、C 生命周期适配 | 逐能力测试后开启；unsupported 不降级；生成任务只有一个执行 owner |
| M4 | 迁移 dry-run/apply、真实样本与回退 | 工程副本上等价样本全绿；blocker 不写盘；旧默认入口暂不切换 |
| M5 | Studio 前端接入、布局分离、统一 preview/commit | 前端消费 resolved 契约，草稿/冲突不丢；无需等待全部算法或 HIL |

**M5 阶段一实现状态（2026-11-17）**：Studio 按 `efw.json` 版本进入 `legacy/v2` 模式。v1 保留现有画布并显示迁移面板；v2 显示只读执行计划与 `generate.v2.preview/commit`，不再调用 legacy analyze/generate。RPC 新增 `service.capabilities`、`project.migrate.preview/commit`、`blueprint.check`、`generate.v2.preview/commit`。v2 画布编辑、`blueprint.save`、旧路径删除与默认示例全局切换列为 M5-b，避免后端硬切后界面不可编辑。

**M5-b1 实现状态（2026-11-17）**：`layout.json` 有独立闭合 schema 与读取/警告；`blueprint.save` 已支持双 revision、operation_id 幂等、journal 回滚、`.efw/write.lock` 与 `prepared/committing` 恢复。UI 仅读取布局并展示损坏/过期警告，拖拽与画布编辑仍属于 M5-b2。

**M5-b2 实现状态（2026-11-17）**：v2 页签默认进入可交互画布；节点/端口来自 `blueprint.check.resolved`，坐标与模块视图来自 `layout.json`。拖动节点只写 layout；连线先经 `blueprint.connection.check`，通过后才以 `blueprint.save` 写入 `efw.json`。检查器支持 props 与 adapter/preset 绑定编辑；主蓝图层视图不写 layout。

**M5-b3 实现状态（2026-11-18）**：画布支持按图层新增组件（根层 module/topic，模块内 task/adapter/原语）、删除节点与连线，并级联清理子模块、相关连线、布局条目与 `init_after` 引用；Shift 多选后拖动、Delete 删除，撤销/重做保留最近 50 步（Ctrl+Z / Ctrl+Shift+Z）。编辑状态集中在 `useV2Blueprint`，纯模型操作在 `v2BlueprintController`；保存仍走同一 `blueprint.save` 串行队列。新增适配件默认未绑定，检查会报错，属于允许保存的草稿。状态机迁移编辑与 legacy 画布删除仍不在本阶段。
| M6 | L2、STM32 构建与资源报告；在线参数仅在独立契约冻结后加入 | 数值、权限、安全周期与目标编译门禁 |
| M7 | flash/HIL 集成与目标证据 | 受保护 manifest、当前镜像验证；无硬件明确阻塞，不伪造通过 |

“前端后接入”指先稳定模型/编译接口，不是先做完全部算法、烧录和 HIL 才接已有画布。每阶段只发布实际完成的能力。

M5 默认入口切换前，旧路径可作为隔离的迁移对照，现有 UI 继续使用原默认工程；M4 在副本/fixture 上验收，不提前改写默认示例。v2 编译器绝不能在失败时回退到旧路径。正式切换提交同时更新 UI、Service、Electron 白名单、测试、文档和默认示例，并删除旧生成/读取路径；迁移器自己的 v1 reader 除外。避免出现后端已硬切但当前界面完全不能工作的中间状态。

---

## 17. Python 编译器接口（拟新增）

### 17.1 依赖方向

```text
CLI / Service / Studio RPC
          |
   project snapshot loader       项目路径、revision、源码快照、缓存刷新
          |
   compiler.resolve              schema、注册表继承、绑定、端口/话题/类型
          |
   compiler.validate             全图语义、能力、生命周期与资源检查
          |
   compiler.schedule             task 所有权、即时 DAG、guard/state region
          |
   compiler.codegen              只读取已通过检查的 resolved graph + 执行计划
          |
   artifact transaction          预览、token、写锁、提交/恢复
```

`compiler/` 不导入 React、RPC、subprocess、项目写盘或硬件工具；codegen 不调用 `project._node_ports()`，不扫描源码，也不直接打开 `efw.json`。

### 17.2 输入快照

以下类型位于目标 `efw_studio/compiler/api.py`；实现可以用小型 frozen dataclass，嵌套数据也必须复制/冻结，不能只冻结外层然后让后台索引改内部 dict：

```python
from dataclasses import dataclass
from typing import Mapping

@dataclass(frozen=True)
class SourceFile:
    path: str                 # 项目相对 POSIX 路径
    sha256: str
    content: str

@dataclass(frozen=True)
class CompileOptions:
    optimize_slots: bool = False

@dataclass(frozen=True)
class ProjectSnapshot:
    model: Mapping[str, object]
    model_revision: str       # 文件原始字节 revision，仅用于并发保护
    sources: tuple[SourceFile, ...]
    source_index: "SourceIndexSnapshot"
    profile: "ResolvedPlatformProfile"
    build_context: "EffectiveBuildContext"
    runtime_source_hash: str
    registry: "ResolvedRegistry"
    source_map: "SourceMap"   # 当前 JSON Pointer，不参与稳定 IR hash

@dataclass(frozen=True)
class Artifact:
    name: str                 # 仅允许受管理的 generated/ 相对路径
    content: str
    sha256: str
```

`SourceIndexSnapshot/ResolvedPlatformProfile/ResolvedRegistry/SourceMap` 是 §17.3 的结构化契约，EffectiveBuildContext 见 §23.5，不是任意回调/插件对象。source_index 必须与 sources 的 SHA-256 和 effective_build_hash 对应；需要的头文件、预处理配置和 profile/SDK 指纹纳入快照，不用“缓存还在”代替内容一致。

索引 worker 尚未完成时 loader 等待/同步补齐；超出截止时间返回 `INDEX_NOT_READY`，不得拿旧签名生成。检查与生成都使用单次完成的快照，后台刷新只能产生下一份快照。

### 17.3 解析/计划对象

| 类型 | 必须字段 | 不允许包含 |
|---|---|---|
| `SourceIndexSnapshot` | 文件摘要、effective_build_hash、函数定义/声明、参数位置、记录字段、解析置信度、条件编译歧义 | 可被 worker 原地修改的共享缓存 |
| `ResolvedRegistry` | schema/version、hash、展开后的组件定义、内置实现版本、能力 | 动态加载的项目代码 |
| `ResolvedPlatformProfile` | kind/id、hash、runtime ABI、能力、时钟/存储上限、源码/头文件配置 | 任意用户提供的 shell 命令字符串 |
| `ResolvedGraph` | 稳定节点 ID、角色、模块/任务归属、端口、规范化绑定、槽位、话题、状态组 | 画布坐标、运行时指针、磁盘缓存对象 |
| `ExecutionPlan` | version、tasks、init/stop 顺序、guarded steps、state regions、previous captures、channels、资源报告 | 原始 JSON 数组遍历策略、第二套任务 config |
| `SourceMap` | 当前节点/连线/绑定 ID 到 JSON Pointer 或 C 源码位置 | 被用作执行身份的数组下标 |

计划的普通 step 使用 §23.4 的闭合 `op.kind`：`call/branch/publish/poll/native/algorithm`；gate 是已类型化事件或 current 槽位引用，不是用户 C 表达式。step 显式列出输入读取模式、输出槽位和成功令牌；失败统一中止当前任务。状态机在独立 state regions 中执行。

每个可执行节点必须能确定唯一 init/tick 所有者。通过普通控制/current 数据链同时被多个 task 根拥有时报告 `EFW0322`；previous 不传播所有权。同模块 init 输出可经 previous 提供启动后的历史值，但不得把 init 节点偷偷安排到周期任务重跑。

没有 init/tick 执行根的全空图、孤立可执行节点均不能通过生成检查；允许保存在草稿中。状态 region 自动归属同模块唯一 tick，没有 tick 的状态组报告所有权错误。

`schedule.json` 顶层字段：

| 字段 | 说明 |
|---|---|
| `version` | 当前为 1，与模型 version 分开 |
| `input_fingerprint` | 规范化编译输入摘要 |
| `task_order` | 完整 task ID 数组，决定注册顺序 |
| `tasks` | ID、模块、canonical config、previous 捕获、subscriber 快照、state region、guarded steps |
| `initialization` | context/通道准备、binding init、task.init 执行的稳定顺序 |
| `shutdown` | 逆序清理清单及条件；只清理成功完成初始化的实例 |
| `channels` | topic 模式、所有者、缓冲容量与端点 |
| `resources` | 已知字节/unknown、数量与门禁 |

### 17.4 公开函数与结果不变量

```python
def resolve_model(snapshot: ProjectSnapshot) -> "ResolveResult": ...
def check_project(
    snapshot: ProjectSnapshot,
    options: CompileOptions = CompileOptions(),
) -> "CheckResult": ...
def compile_project(
    snapshot: ProjectSnapshot,
    options: CompileOptions = CompileOptions(),
) -> "CompileResult": ...
```

| 结果 | 字段 | 不变量 |
|---|---|---|
| `ResolveResult` | `diagnostics, graph` | graph 可部分解析供草稿 UI 使用；不能直接交给 codegen |
| `CheckResult` | `ok, diagnostics, graph, plan, semantic_hash, input_fingerprint` | 只有全部检查通过才有非空 plan；ok 等于无 error 且 plan 完整 |
| `CompileResult` | `ok, diagnostics, plan, artifacts, lock` | 失败时 artifacts 为空、lock/plan 不可作为可执行产物发布；成功时产物集合完整 |

- `check_project()` 包含执行规划与能力验证，不能出现 check 绿但 graph 根本无法安排执行的情况。若 schema 非法而无法完成规范化，semantic_hash/input_fingerprint 为 null，另返回原始输入 request_hash；失败不能伪造有效摘要。
- `compile_project()` 使用同一个检查实现；内部 codegen 只接受同一 fingerprint 下已验证的 graph + plan，类型、props、绑定和 context 来自 graph，执行来自 plan；不回查原始 model，普通业务错误不能通过 `None` 表示。
- schema/图错误返回 Diagnostic；路径/读盘/索引未就绪是应用层 ServiceError；内部不可恢复 bug 在边界转 `INTERNAL`，完整栈写 stderr。
- 核心函数对同一快照和选项无外部副作用；check 不写 lock 或 generated。
- Python 返回对象与 RPC JSON DTO 通过单一序列化适配，不手写第二套图规则。

### 17.5 两种摘要与生成 token

- `semantic_hash`：规范化源模型摘要；不含 layout、JSON 键/集合顺序，不代表源码未改变。
- `input_fingerprint`：semantic_hash + sources/index 依赖摘要 + registry/profile/compiler/schema/runtime ABI/runtime_source_hash/effective_build_hash + options。
- 产物和 lock 只写规范化 fingerprint，不写原始 model revision，否则数组重排会破坏确定性。
- preview token 是不透明操作凭据，绑定 fingerprint、模型原始 revision、已有受管理文件状态和操作域；token 不写入生成物。
- **layout 不进入 token**；源码、有效 registry/profile、生成选项、语义模型或生成区被外部改写会使 token 失效。仅重排模型字节也可因 revision 变化使旧 token 失效，但重新生成的语义产物必须相同。

token 采用版本化、自包含编码：`v2.<operation>.<base64url(envelope)>.<sha256(envelope)>`。envelope 只含 operation、input_fingerprint、model_revision、已有 lock revision/受管理文件摘要及经过校验的 options；commit 解码后从请求 path 重新取快照核对，绝不信任 envelope 指定文件路径或 C 内容。operation 区分 generate/migrate。该摘要用于状态匹配，不是身份认证或硬件授权签名；本地 RPC 权限和烧录确认仍需独立控制。自包含 token 使 CLI preview/commit 跨进程可用，不要求 preview 写临时状态文件。

---

## 18. RPC 与文件提交接口（目标 API v2）

### 18.1 协议兼容与能力发现

继续使用 stdio JSON Lines，不引入第二套 HTTP 业务协议：

```json
{
  "id": 17,
  "method": "blueprint.check",
  "params": { "path": "/workspace/sensor_demo" }
}
```

成功协议行为 `{id,result}`；调用失败为 `{id,error:{code,message,data?}}`。`blueprint.check` 的业务诊断不是传输异常：检查不通过仍返回 `result.ok:false`。stdout 只写协议；stderr 写日志。

新增 `service.capabilities`，参数 `{}`，返回以下结构；示例类型名不是现有实现：

```ts
interface ServiceCapabilities {
  api_version: 2;
  compiler_version: string;
  schema_versions: number[];
  runtime_abi: string;
  methods: string[];
  profiles: { id: string; kind: 'host' | 'stm32' }[];
  features: {
    component_types: string[];
    read_modes: ('current' | 'previous')[];
    topic_modes: ('latest' | 'queue')[];
    state_regions: boolean;
    parameter_staging: boolean;
    slot_optimization: boolean;
  };
}
```

方法出现在 capabilities 中才代表支持；profile 具体能力还需结合 registry/check。旧服务没有该方法时 UI 明确提示版本不兼容，不靠请求失败后回退到旧生成器。Electron IPC 与浏览器桥必须原样保留 `error.code/data` 和超时，不再把所有错误压成 `BACKEND` 或普通字符串。

### 18.2 方法表

| 方法 | 参数 | 返回与副作用 |
|---|---|---|
| `service.capabilities` | `{}` | 支持版本、方法与实际能力，无写盘 |
| `blueprint.registry` | `{path}` | 有效注册表、hash、组件/参数/绑定契约；含合法项目扩展 |
| `blueprint.check` | `{path, model?, options?, expected_revision?, include_ir?}` | CheckResponse；省略 model 则读磁盘，否则检查内存草稿；无模型/生成物写入 |
| `blueprint.connection.check` | `{path, from_node, from_port, to_node, to_port, channel?, model?, id?}` | `{ok, channel, link, from, to, diagnostics}`；只返回相对基线新增的诊断，不修改草稿；`model` 省略时读磁盘 |
| `blueprint.save` | `{path, model, layout?, revisions, operation_id}` | 可恢复幂等写事务；返回新 revision 与保存后诊断 |
| `generate.preview` | `{path, options?}` | 检查磁盘已保存模型；成功返回完整文件/token；失败零产物，无写盘 |
| `generate.commit` | `{path, token, operation_id}` | 重新核对输入快照与旧生成区状态后事务提交；返回生成物/lock revision；幂等规则见 §23.6 |
| `project.migrate.preview` | `{path}` | 候选文件、变更清单、blocker、时序差异、token，无写盘 |
| `project.migrate.commit` | `{path, token, operation_id}` | 备份后提交候选模型/布局，无生成/构建/烧录 |
| `project.operation.get` | `{path, operation_id}` | 查询写操作状态与原始结果，无新的写入；见 §23.6 |
| `build.run` | `{path}` | 校验当前 input/lock/artifact 后启动现有构建会话，返回 session |

`path` 仍接受当前后端约定的本机项目绝对路径；模型、header、artifact 内部只接受项目相对安全路径。示例里的 Linux 路径不是 Windows 客户端必须使用的格式。

`expected_revision` 若提供，必须等于当前磁盘 efw.json revision，否则 check 返回操作错误 CONFLICT；检查内存 model 也不因此隐式保存它。`include_ir` 默认 false；`options` 使用 §17.2 CompileOptions，首版 optimize_slots=true 必须报未支持能力，不能悄悄忽略。

候选连线检查只返回该候选新引入的问题；其他未绑定节点不妨碍用户继续画图。若缺失端点/类型信息无法证明候选合法，则 `allowed:false` 并给出原因；这不替代生成时全图检查。

### 18.3 检查结果 DTO

```ts
interface ResolvedPort {
  name: string;
  label: string;
  channel: 'event' | 'data';
  value_type: DataType | 'void';
  required: boolean;
  slot_id?: string;
  topic_id?: string;
}
interface ResolvedNodeView {
  id: string;
  type: string;
  role: 'structural' | 'primitive' | 'adapter' | 'preset' | 'native' | 'algorithm';
  parent?: string;
  task_id?: string;
  props: Record<string, string | number | boolean>;
  inputs: ResolvedPort[];
  outputs: ResolvedPort[];
  binding_status: 'not_applicable' | 'missing' | 'invalid' | 'valid';
}
interface CheckResponse {
  api_version: 2;
  compiler_version: string;
  ok: boolean;
  request_hash: string;
  semantic_hash: string | null;
  input_fingerprint: string | null;
  diagnostics: DiagnosticV2[];
  resolved: {
    nodes: ResolvedNodeView[];
    slots: ResolvedSlotView[];
    topics: ResolvedTopicView[];
    tasks: ResolvedTaskView[];
  };
  schedule: ExecutionPlanView | null;
  ir?: ResolvedGraphView;
}
```

`ResolvedSlotView` 字段见 §6.1；`ResolvedTopicView` 包含 id/name/mode/payload_type/publisher/subscribers/capacity/overflow；`ResolvedTaskView` 包含完整 ID/module/config/owned_nodes；`ExecutionPlanView/ResolvedGraphView` 是 §17.3 的 JSON 表示。图非法时 schedule 为 null，resolved 可保留已证明合法的部分，但不能补出假端口和 `unknown` 可连类型。

为保证快速编辑，后台检查请求可被较新草稿取代；结果带 request_hash（请求模型的确定性 JSON 字节摘要），UI 结合自身请求序号只接纳对应草稿结果。合法输入另有 semantic_hash；非法输入无法规范化时后两种摘要为 null，schedule 为 null。

### 18.4 保存请求与结果

```ts
interface BlueprintSaveRequest {
  path: string;
  operation_id: string;
  model: Record<string, unknown>;  // 必须能无损保存尚未通过 schema 的草稿
  layout?: Record<string, unknown>;
  revisions: { model: string; layout?: string };
}
interface BlueprintSaveResponse {
  saved: true;
  operation_id: string;
  revisions: { model: string; layout?: string };
  analysis: CheckResponse | null;
  analysis_error?: { code: string; message: string };
}
```

- `revisions.model` 必填，沿用现有 revision 格式；layout 只有请求写入时才要求 revision。目标不存在用空串，已存在必须匹配。
- 保存的 model 是输入对象，不过滤未知字段、不自动删 legacy、不注入推导端口。
- 业务检查失败不撤销保存。若文件已保存但索引暂不可用，返回 `saved:true, analysis:null, analysis_error`；不能让 UI 误认为保存没发生并重复覆盖。
- 双文件保存先检查两个 revision。若任一冲突，在任何写入前失败，保留全部草稿；不偷偷只保存其中一个。
- 原 `file.read/write` 保留给文本编辑，并将 `layout.json` 纳入安全白名单；`efw.lock` 和 generated 只读，不能通过通用写文件绕过生成事务。
- `project.open` 在 v2 增加 `schema_version/layout/layout_revision/capabilities`，保留原文件/函数/类型返回。layout 缺失对应空布局和空 revision。

### 18.5 生成结果、提交和崩溃恢复

```ts
type GeneratePreviewResponse =
  | { ok: false; diagnostics: DiagnosticV2[]; files: []; token: null }
  | {
      ok: true;
      diagnostics: DiagnosticV2[];
      input_fingerprint: string;
      token: string;
      files: { name: string; content: string; sha256: string }[];
      lock: Record<string, unknown>;
    };
interface GenerateCommitResponse {
  committed: true;
  operation_id: string;
  input_fingerprint: string;
  files: string[];
  removed: string[];
  lock_revision: string;
}
```

不得接收客户端自行提交的 C 内容或输出路径作为生成 commit；commit 只接受服务端给出的 token。新操作遇到过期/错误操作域 token → `CONFLICT`，无写入。源码在预览后变化，即便生成 C 碰巧不变，也必须重新预览。已完成 operation_id 的完全相同请求先重放原结果，不因其成功提交改变了 lock 而误报 token 过期。

事务过程：

1. 获取项目级生成/保存写锁；有未恢复事务先恢复或拒绝操作。
2. 重建新鲜输入快照，核对 token、模型/source revision、所有权与已有文件摘要。
3. 在项目内 staging 写全部新文件，完成 flush/fsync，记录旧内容、预期摘要与恢复日志。
4. 对受管理文件逐个 `os.replace`；过期旧文件仅按 §11.3 安全移除。
5. 最后提交新的 `efw.lock`，完成 journal 标记并清理 staging。
6. 应用入口/build 在事务未完成或 lock/文件摘要不一致时拒绝使用产物；重启后按 journal 完成或恢复，不把混合代目录当成功。

这是**可恢复的多文件事务**，不是声称多个 `os.replace` 天然一起原子。项目写锁仅协调本工具；外部编辑器不服从该锁，所以需在写入前再次比对并保留备份，不能宣称能绝对阻止任意外部进程在最终检查后的竞态写入。

生成阶段不自动创建 release manifest、不运行硬件动作；build 也不自动生成。lock 过期时返回 `STALE_GENERATED`，让用户重新预览确认。

### 18.6 兼容入口与事件

- `project.analyze` 在 v2 切换后委托 `blueprint.check` 的同一服务函数；旧 `hash` 取 `(semantic_hash ?? request_hash)` 前 12 位，旧 `at` 从 Diagnostic.location 派生，不保留第二套校验器。
- `generate.preview/commit` 保留现有方法名，但通过 `api_version:2` 能力明确新结果结构，旧 UI 必须同步更新，不能假设原返回永远有 token。
- 保留 `index.start/updated/error`、`build.start/log/done`。事件补充 path/session 或 request 标识，使跨项目旧事件不能污染当前窗口。
- 新增 `blueprint.checked` 为可选异步分析通知，包含 path、semantic_hash、input_fingerprint 与结果；同步 check 的结果仍以请求响应为准，不能只靠事件宣布完成。
- 新增 `generate.committed`，携带 path、input_fingerprint、受管理文件名；只在完整事务完成后发送，不逐文件广播成功。
- 事件不直接传输 MCU 高速波形或执行任意 stop/flash；运行时遥测仍属于低优先级控制面。

---

## 19. CLI 契约（拟新增）

### 19.1 入口与命令

当前 `pyproject.toml` 尚无 `efw` console script，且 `tool.uv.package=false`。M2 先提供：

```bash
uv run python -m efw_studio.cli check ./examples/component_binding_demo --json
```

首版正式入口确定为 `python -m efw_studio.cli`；安装式 `efw` console script 不属于 M2 交付，本节 efw 写法只是未来安装后的同义短名，不把它写成今天已经可运行。后续分发时再验证打包配置，不阻塞当前编译接口。

| 命令 | 行为 | 默认写盘 |
|---|---|---|
| `efw check <project> [--json]` | 相同 snapshot/check_project，返回诊断和可选调度摘要 | 否 |
| `efw generate <project> --preview [--json]` | 相同 preview，显示文件差异/摘要与 token | 否 |
| `efw generate <project> --commit --token <token> --operation-id <id> [--json]` | 相同幂等事务提交；与 preview 选项互斥 | 是 |
| `efw migrate <project> --dry-run [--json]` | 相同 migration preview | 否 |
| `efw migrate <project> --apply --token <token> --operation-id <id> [--json]` | 相同 migration commit 与备份 | 是 |
| `efw operation <project> --id <id> [--json]` | 相同 project.operation.get | 否 |
| `efw build <project> [--json]` | 验证 lock，按受支持 profile 构建；不隐式 regenerate | 构建目录 |
| `efw flash/hil <project> ...` | M7 才提供；复用受保护镜像/硬件流程 | 必须显式授权 |

相对 project 路径由 CLI 一次性解析为绝对目录，再交公共应用服务；不要让 core compiler 处理 cwd。跨进程 token 按 §17.5 的自包含契约验证，不依赖上次 CLI 进程内存。

### 19.2 输出与退出码

| 退出码 | 含义 |
|---|---|
| 0 | 命令按契约完成；check 无 error |
| 1 | schema/业务诊断失败，或 migration 有 blocker |
| 2 | 用法、缺参数、参数类型错误 |
| 3 | I/O、revision/token 冲突、索引未就绪、过期生成物、缺工具等操作错误 |
| 4 | 构建子进程失败；JSON 中保留原 process exit_code |
| 5 | 内部非预期错误；详细 traceback 在 stderr |

普通模式显示中文可行动摘要；`--json` 下 check/preview/commit 在 stdout 仅输出一个与 RPC 同形的 JSON 结果，日志在 stderr。长构建可先把日志写 stderr，stdout 最后输出 `{session,ok,exit_code}`，不将混合日志伪装成合法单 JSON。

缺硬件/未支持 capability 不是成功：输出明确 blocker/错误并非零退出。CLI 不 import Electron/Vite，不另写一套生成或迁移规则。

---

## 20. 前端接入与草稿状态

### 20.1 前端可以做与不可以做

| 可以本地处理 | 必须由编译器返回 |
|---|---|
| 选中、拖拽、缩放、布局、搜索、临时拉线 | 端口推导、继承展开、绑定类型、话题投影 |
| 以稳定 ID 编辑模型草稿 | 连接合法性、执行顺序、current/previous 影响 |
| 展示诊断并关联 layout 坐标 | 槽位 ID、类型、可观测参数权限 |
| 在结果未返回时显示 pending | 不得把未知类型显示为“可以连接” |

UI 使用 `blueprint.registry` 和 `CheckResponse.resolved`；旧 `BlueprintCanvas.tsx` 已删除，v2 画布不再复制 `modulePorts/contractFor/stateLinkError` 等权威语义。允许做端点方向这类即时视觉提示，但服务器结论才是生成依据。

### 20.2 状态边界

```text
ProjectSession       项目、能力、服务事件、源码索引版本
BlueprintDocument    语义草稿、磁盘基线、revision、检查结果
BlueprintLayout      布局草稿、单独 revision、视口/选中
TextDocuments        C/H/efw.json 文本草稿与冲突
GenerationSession    当前 preview/token、过期状态、提交结果
```

不要求立刻引入新状态库。先按职责提取 hook/纯组件，避免把所有状态放进一个新 global store。

- efw.json 文本与图形草稿只能有一个可写 owner；另一侧有未保存修改时保持当前锁定策略，提供明确切换/丢弃确认。
- 拖动节点只使 layout dirty，不使语义 dirty，不触发重新生成；布局保存也走 revision 冲突保护。
- 改绑定/端口后，失效连线保留并标红，**不自动删除用户连线**；用户确认后才执行结构修改。
- 未完成绑定可保存；生成按钮在检查失败/pending 时禁用，并展示实际诊断，而不是吞掉保存。
- 检查结果按 request_hash 与调用方请求序号匹配；收到源码/索引/registry 更新后使旧请求失效并重查，旧请求、旧项目或旧索引结果不能覆盖较新状态。前端不自行重算权威 semantic_hash。
- 预览前要求保存语义和相关源码；preview 只针对磁盘快照。布局未保存不阻止生成。
- 生成失败无 token；成功后模型/源码/registry/profile 变化使 token 过期，UI 显示“需要重新预览”。
- 服务错误 `CONFLICT` 保留所有草稿，提供重载/比较，不自动重试覆盖。
- 运行值按 slot ID 匹配当前 input_fingerprint；旧镜像或未知类型数据标注不匹配，不显示为当前图运行事实。

---

## 21. 诊断与错误码

### 21.1 统一 DTO

```ts
interface DiagnosticV2 {
  id: string;  // code + 稳定 subject ID + 原因键，不依赖中文文案
  code: string;
  level: 'error' | 'warn' | 'info';
  phase: 'schema' | 'resolve' | 'validate' | 'schedule' | 'generate' | 'migrate' | 'runtime';
  message: string;
  hint: string;
  location: {
    file: string;             // 相对路径，模型通常为 efw.json
    json_pointer?: string;    // RFC 6901，如 /components/2/bindings/run
    node_id?: string;
    link_id?: string;
    port?: string;
    line?: number;            // C 源码 1-based
    col?: number;
  };
  related: {
    message: string;
    location: DiagnosticV2['location'];
  }[];
  fixes: { id: string; label: string; expected_semantic_hash: string; edits: ModelEdit[] }[];
  at?: string;                // 旧 Problems 兼容字段，切换完成后移除
}
type ModelEdit =
  | { kind: 'insert_component'; component: Component }
  | { kind: 'insert_link'; link: ConnectionLink | TransitionLink }
  | { kind: 'remove_link'; link_id: string }
  | { kind: 'set_binding'; node_id: string; phase: 'init' | 'run' | 'stop'; binding: FunctionBinding }
  | { kind: 'set_link_read'; link_id: string; read: 'current' | 'previous' };
```

`ModelEdit` 只支持已实现的稳定 ID 操作：insert_component、insert_link、remove_link、set_binding、set_link_read；带各操作所需的组件/连线/绑定值，不接受任意文件路径或脚本。首版允许 `fixes:[]`，不提前承诺一键插入 topic 已可用。自动修复先校验 expected_semantic_hash，编辑草稿后重查，不自动写盘。

画布坐标不进入 Diagnostic；UI 用 node_id/link_id 查布局。C 绑定错误在模型位置给主诊断，用 related 指向函数定义/声明。列表按 file、json_pointer、code、subject ID 稳定排列；数组重排可改变定位 Pointer，但不能改变错误 subject。

### 21.2 编译诊断目录

| code | 含义 | 主要位置/恢复建议 |
|---|---|---|
| `EFW0100` | 模型版本不支持 | /version；显式迁移或升级服务 |
| `EFW0101` | schema 字段/范围/必填错误 | 具体字段，不隐式纠正 |
| `EFW0102` | 未知执行字段 | 具体字段；保留草稿，人工修正 |
| `EFW0103` | ID、观测名或继承定义冲突 | 冲突定义及 related |
| `EFW0200` | 未知组件/基类或非法覆盖 | /components 或 registry 描述文件 |
| `EFW0210` | 绑定必填或函数定义缺失 | /bindings/run；选择已暴露定义 |
| `EFW0211` | 参数/返回/context 类型不匹配 | 绑定与 C 签名位置 |
| `EFW0212` | 源码解析/条件编译不确定 | 源码位置；补目标索引，不猜签名 |
| `EFW0300` | 端点缺失、方向或 channel 错误 | link ID 与 from/to |
| `EFW0301` | data/record 类型不匹配 | 两端相关位置；显式类型转换 |
| `EFW0302` | 重复连线或非法 fan-in/out | 冲突连线 related |
| `EFW0303` | 必需输入缺失/激活不可达 | 节点/端口；补连接或调整触发 |
| `EFW0310` | 跨层级/跨模块直接连接 | 连线；显式 topic 与模块边界 |
| `EFW0311` | topic 路由、引用或载荷不一致 | topic_ref 与根图路由 |
| `EFW0320` | 即时依赖环 | 稳定环路 ID；使用明确 previous 边界 |
| `EFW0321` | 状态组/迁移/优先级非法 | state/transition ID |
| `EFW0322` | task 所有权、周期或执行计划冲突 | 任务/重复拥有的节点 |
| `EFW0330` | 运行时预算/截止期违规的控制面映射 | 关联任务；不是替代 C status 的字符串快路径 |
| `EFW0340` | 节点、读取模式、通道或目标能力未实现 | 显示缺失 capability，禁止静默降级 |
| `EFW0500` | 目标资源门禁或容量约束 | profile/资源报告；未知 ABI 大小通常 warn，硬容量超限 error |
| `EFW0600` | 无法保证等价迁移 | 旧字段和人工待办，拒绝 apply |

运行时只记录固定数字 ID、状态、计数和时间；低优先级控制面按 manifest 转成 `EFW0330` 等 DTO，不能在 ISR/实时任务格式化中文 JSON。

### 21.3 操作错误与业务诊断分离

继续使用现有 `BAD_PATH/BAD_NAME/NOT_FOUND/CONFLICT/BAD_PARAMS/BAD_METHOD/TOOLING/INTERNAL`。新增应用层错误：

| code | 含义 |
|---|---|
| `INDEX_NOT_READY` | 截止时间内未取得新鲜源码快照 |
| `STALE_GENERATED` | 模型/源码/版本与 lock 或 artifact 不一致 |
| `TRANSACTION_PENDING` | 有未完成文件事务，需先恢复 |
| `TOO_LARGE` | 请求/响应、token、图或操作记录容量超出公开上限，不截断返回成功 |

索引/文件系统不可用不是“图合法但无节点”；传输错误也不是 `EFW0320`。RPC 与 CLI 都保留 code 和 data，前端才能正确保留草稿、提示重试或引导恢复。

---

## 22. 代码落点、类型生成与完成定义

### 22.1 目标目录（按阶段创建，不一次搬空）

```text
schemas/
  blueprint-v2.schema.json          # JSON Schema 2020-12
  component.schema.json
  layout.schema.json
  lock.schema.json
  blueprint-ir.schema.json
  schedule.schema.json
  observables.schema.json
efw_studio/
  generated/blueprint_v2.py          # 生成 TypedDict，不含运行时语义
  source/
    parser.py                       # 现有 c_parser.py + 签名解析边界
    index.py                        # 分片缓存、快照、刷新
    properties.py                   # 显式源码属性编辑
  compiler/
    api.py                          # §17 DTO 与公开入口
    resolve.py                      # registry/port/binding/type
    validate.py                     # 语义与诊断
    schedule.py                     # DAG、guard/state、task owner
    codegen.py                      # 消费已验证 graph + plan 生成 artifact
  project.py                        # 项目/源码路径、导入与文档 I/O
  artifacts.py                      # preview、token、事务、lock
  migration.py                      # 独立 v1 reader 与迁移报告
  cli.py                            # 只做参数/输出适配
  registry.py                       # 有效注册表加载，不负责画布逻辑
  service.py                        # RPC 分发、会话与事件
  server.py                         # 保留 stdio 边界
ui/
  generated/blueprint-v2.ts
  blueprint/                        # 文档状态、RPC 客户端、布局/检查协调
  components/                       # 画布/节点/属性面板纯展示
tests/
  compiler/                         # schema、绑定、调度、诊断
  golden/                           # 稳定完整产物
  runtime/                          # 生成 C 的 Host 行为
  migration/                        # 等价与拒绝写盘样本
```

不要为满足目录图创建空模块。先提取能用失败测试验证的职责，再把旧入口变薄；迁移完成后删除不再调用的旧实现，不保留“备用 fallback”。

### 22.2 当前函数到目标职责

| 当前位置 | 目标 | 必须保持/替换的边界 |
|---|---|---|
| `project.py` 文件读写、导入、安全路径 | project/fsutil | 保留 revision、原子单文件写、安全路径 |
| `_iter_signatures/_signature_diagnostics`、`c_parser.py` | source/parser | 保留暴露注解、源码位置；增加解析可信度 |
| `_index_*` | source/index | 独立不可变快照；不让编译器持有后台共享 dict |
| `_source_properties/set_source_property` | source/properties | 显式源码编辑与运行参数分开 |
| `_module_ports/_node_ports/_runtime_ref` | compiler/resolve | 产出唯一端口/边界 IR，前端复用 |
| `_model_diagnostics` | compiler/validate | schema 与语义分开，统一 Diagnostic |
| `_graph_machines/_state_machine_runtime` | resolve/schedule/codegen | 状态 region 独立，移除 legacy 持久模型 fallback |
| 三条 `_component*_runtime` | schedule/codegen | 合并为唯一 plan，不能按 period 是否存在分路 |
| `generate_preview/commit` | artifacts + compiler | 全图检查闸门、快照 token、可恢复提交 |
| 旧 `BlueprintCanvas` 中语义推导（已删除） | 后端 resolved + frontend adapter | 不再自行删除失效边或决定执行顺序 |

### 22.3 Schema 与类型生成工具链

确定采用以下工具类别与输出格式，而不是手写 TS/Python 两份类型；具体补丁版本属于 M1 兼容性验证门禁：

- 结构验证：Python `jsonschema`，使用 Draft 2020-12。
- TS 类型：`json-schema-to-typescript`。
- Python 类型：`datamodel-code-generator`，输出 `typing.TypedDict`，目标 Python 3.10；不因此把 runtime 全改成 Pydantic。
- JSON 摘要：Python RFC 8785 JCS 实现（采用 `rfc8785` 包），验证数字/Unicode fixture；不能用 json.dumps 的排序参数代替。
- 新依赖在 M1 选定兼容版本并锁进 `package-lock.json/uv.lock`；工具版本也是生成工具链的一部分。本次文档修改不擅自安装依赖。

拟新增的生成命令：

```bash
npx json2ts -i schemas/blueprint-v2.schema.json -o ui/generated/blueprint-v2.ts
uv run datamodel-codegen --input schemas/blueprint-v2.schema.json --input-file-type jsonschema --output-model-type typing.TypedDict --target-python-version 3.10 --disable-timestamp --output efw_studio/generated/blueprint_v2.py
```

上述命令待 schema/依赖落地后才可运行。生成脚本应写临时目录再逐字节比较，CI 不通过改写工作区来“修好”过期类型。生成文件带来源注释、不得手改；结构校验仍运行 schema，TypedDict 只提供静态提示。

`component/layout/lock` 的类型也按同一工具链生成；RPC 业务 DTO 集中定义并测试序列化，不借 schema 生成器假装实现了图语义。生成器不能表达的 schema 限制仍由运行时 validator 验证，并用正反例覆盖。

### 22.4 完成定义与首个提交范围

首个实施提交只做 M0/M1 的可验证部分：

1. 把 §1.1 的缺分支/静默生成问题固化为独立失败回归，不顺手改用户 demo。
2. 建立最小 schema 与 §8.3 fixture，生成 TS/Python 类型并验证结构正反例。
3. 定义 Diagnostic/快照/CheckResult，旧 analyze 暂时通过适配保持接口，v2 能力默认关闭。
4. 将源码快照/端口解析从 project.py 提取为可测试边界；不要同时重写 UI、C Scheduler 和硬件脚本。

最终完成必须同时满足：

- 单一编译入口，v2 无旧生成器 fallback；所有支持能力有行为测试。
- 非法图不产生可提交文件，合法图具备可复现 IR/计划/C/lock。
- 实际迁移清单通过，无法等价迁移的工程不被破坏；用户源码/布局冲突可恢复。
- Studio、CLI、浏览器桥与 Electron 返回同样的业务结果与错误码。
- Host 行为、算法数值、目标构建、资源与 HIL 各有独立证据；未接硬件明确标为未完成。
- 对应 schema、文档、接口类型和默认示例在切换提交中同步更新；历史文档不再指导开发者继续扩展旧路径。

**重构的最终产出不是更多目录，而是一份模型只有一种可检查、可解释、可运行的执行含义。**

---

## 23. rev.3 接口与设计选择定稿

本节将上一轮未关闭的选择落实为首版契约；前文已同步对应字段。这里的“定稿”只冻结设计，不冒充 schema、编译器或硬件实现完成。首版指 M2–M5 的基础编译/编辑能力；M6/M7 扩展另有门禁。

### 23.1 通用适配件：显式可配置数据端口，固定控制端口

**确定选择：** 不以“一输入、一输出、f32”限制通用函数，也不恢复“参数名就是端口名”。

- sensor.custom、processor.custom、actuator.custom、system.action 是通用 adapter，实例可提供 `ports.inputs/outputs`，每组 0..16 个，仅包含 data 端口。
- 未提供 ports 时使用 §8.5 的默认数据契约；提供时必须同时给出 inputs 和 outputs，**整体替换**默认 data ports，不按名称局部合并。
- run/done 控制端口由内置定义提供，不能增删、改名或通过 ports 声明；data 端口不能与同方向控制端口重名。
- 数据类型可为已支持的标量或 record；每个输入必须连接，每个输出必须由绑定恰好写入一次。显式声明但从不写出的输出是 error。
- 零 data 端口的 void/status 函数合法，必须由 run 激活。这样可表达现有 F103 的 `SensorService_EfwUpdate(void)` 等更新函数，而不是虚构返回值。
- descriptor 的 `port_policy` 为 `instance_data` 或 `fixed`；只有通用 adapter 使用前者。preset 继承通用 adapter 时可固定 data ports，之后实例不得改动。
- 项目级 preset 只组合现有数据/绑定语义，不注入代码。遇到不同固定端口契约时新增 preset ID，不覆盖同名内置组件。

完整的实例片段：

```json
{
  "id": "mix", "type": "processor.custom", "parent": "control",
  "ports": {
    "inputs": [
      { "name": "measured", "value_type": "f32" },
      { "name": "target", "value_type": "f32" }
    ],
    "outputs": [{ "name": "command", "value_type": "f32" }]
  },
  "bindings": {
    "run": {
      "function": "compute_output",
      "args": [
        { "param": 0, "source": { "kind": "port", "name": "target" } },
        { "param": 1, "source": { "kind": "port", "name": "measured" } }
      ],
      "returns": { "kind": "value", "port": "command" }
    }
  }
}
```

对应 `float compute_output(float setpoint, float feedback)`。改 C 参数名字不改变图；交换 C 参数位置但类型相同，编译器**无法推断业务意图**。每次签名顺序/来源变化需用户确认映射，不能宣称类型校验能证明同类型参数没有接反。

迁移时保留合法的旧数据端口 ID，并把它写进显式 ports；迁移器依据旧端点与真实参数位置构造映射，不强制将 raw/value 改为 in。旧 topic 的 Context 转换函数不是端口形态问题，有副作用或无法显式表达时仍为迁移 blocker。

### 23.2 C 索引可信边界与接口

**确定选择：** source 层使用有效目标编译上下文调用可信工具链进行预处理，再由 AST 提取签名/typedef/记录事实。首版不强制安装 Clang；不能解析的目标形态拒绝生成，而不是放宽验证。

```python
from typing import Protocol

@dataclass(frozen=True)
class TranslationUnitSpec:
    source: str
    compiler_id: str
    defines: tuple[tuple[str, str], ...]
    include_roots: tuple[str, ...]
    language: str             # 首版固定 c11
    target_flags: tuple[str, ...]  # 由受支持 profile 产生，不是任意 shell 字符串

@dataclass(frozen=True)
class SourceIndexRequest:
    files: tuple[SourceFile, ...]
    units: tuple[TranslationUnitSpec, ...]
    effective_build_hash: str

class SourceIndexProvider(Protocol):
    def index(self, request: SourceIndexRequest) -> "SourceIndexSnapshot": ...
```

- provider 只产出事实，不决定组件端口或执行顺序；subprocess 位于 source 层，编译核心仍不启动进程。
- 每个绑定函数必须找到目标配置下的有效定义；声明和定义必须相容。不同 TU 给出矛盾签名、同名 static 或条件编译多解均报 EFW0212。
- 函数条目保留 definition 文件/行、返回/参数的规范化类型、typedef 来源和验证状态 `verified/discovery/ambiguous`。只有 verified 可用于生成，其他状态可展示为索引候选。
- regex/fallback 的记录固定为 discovery；手写类型别名、fake headers 或“忽略扩展关键字”不得自动升级为 verified。
- `efw_status_t` 必须从有效头文件确认，不能仅按拼写判定；scalar/record 也不能只按变量名字猜类型。
- 实际宏/include/目标参数来自 §23.5；缺工具链返回 TOOLING，不伪装成“找不到函数”。解析内容不支持则返回 EFW0212，二者分开。
- M2 保证 Host C11 子集；复杂 STM32 TU 先禁用其能力，只有预处理与签名 fixture 通过后才发布。将来替换为 Clang provider 不改变上述接口。
- 2026-11-17 已落地首版 provider（`efw_studio/source/toolchain.py`）：GCC 兼容 `-std=c11 -fsyntax-only -aux-info`，只接受项目内文件；构建上下文来自 v2 `build.defines/extra_include_roots`、`platform.include_roots`，v1 读取 Keil `.uvprojx` 首个 `<Target>`；探测顺序 `EFW_CC` → `arm-none-eabi-gcc` → `gcc`，Windows 下经 WSL 调用。单 TU 编译失败回退 discovery 并 warn，不阻断其他 TU。模型引用的 record 头文件另以 `-x c` + stdin `#include` 作为独立 TU 索引，覆盖未被任何 `.c` 包含的 `static inline` 转换钩子。struct 字段事实用 `-E -P` 预处理头文件后解析，只有预处理与解析都成功才 verified；`context.initial` 仅接受这些字段事实，生成 C99 指定初始化。
- 绑定事实不证明整个工程链接成功；仍需目标编译/链接，以及对使用类型的 sizeof/对齐约束检查。
- 索引 deadline 固定默认 120 s，可由调用层选择更短等待；超时不接受旧快照。索引缓存是可重建工具数据，不计入“check 写入业务文件”。

### 23.3 初始化依赖与生成生命周期

**确定选择：** `module.init_after` 表示“前置模块已完成 binding init 与 task.init”，不是依赖模块名称，也不是运行期任务优先级。

- 缺失引用、自引用、跨项目引用、重复引用均报 schema/引用错误；环路报 EFW0322 并给出模块链。
- 配置 DAG 使用 Kahn，多个可选模块按 ID 字节序取最小值；shutdown 使用实际成功初始化栈的逆序。
- prepare 一次性准备所有静态存储、context 初值、槽位初值与 owned 通道，不调用用户函数，不注册 Scheduler task。
- 应用随后完成 HAL/资源 handle 绑定；这些 handle 不出现在持久化模型。应用绑定失败时调用 shutdown，不能继续 configure。
- configure 按模块顺序处理：该模块 binding init（按其执行依赖 DAG 的稳定顺序去重）→ task.init 链。无 init 的实例在处理到它时标记初始化完成；每个实例只入清理栈一次。
- 所有模块成功后注册 canonical task。部分注册失败则只注销本次已注册项，随后清理实例；不注销应用其他任务。
- 用户函数对全局/static 状态与外部硬件的修改不能由编译器自动回滚；rollback 只保证已声明 stop 和任务注册清理。依赖未声明的硬件时序不会被自动猜测。

生成适配器的本 epoch 状态：

| 当前状态 | 操作 | 结果 |
|---|---|---|
| UNPREPARED | prepare | 成功进入 PREPARED；失败进入 FAILED |
| PREPARED | prepare | ALREADY_EXISTS，不重复准备 |
| PREPARED | configure | 成功进入 CONFIGURED；失败完成回滚后进入 FAILED |
| UNPREPARED | configure | NOT_READY，不隐式 prepare |
| CONFIGURED | prepare/configure | ALREADY_EXISTS |
| FAILED/CLOSED | prepare/configure | INVALID_STATE；需要新的 efw_init epoch |
| 任一状态 | shutdown | 取得 owner 后清理当前拥有对象，进入 CLOSED；未配置也允许安全空清理 |
| CLOSED | shutdown | 返回第一次 shutdown 的状态，不重复副作用 |

表中错误名对应既有 `EFW_ERR_*`。prepare/configure 仅 CONFIGURING；shutdown 仅允许 CONFIGURING 或已静止的 MAINTENANCE/SAFE_STOP。RUNNING 中调用 shutdown 返回 INVALID_STATE；重入/并发无法获得 owner 返回 BUSY，不改变内部状态。SAFE_STOP 的设备命令屏障不被绕过。

当 configure 已失败并自动回滚时，后续 shutdown 只清理仍持有的对象，不重调已经 stop 的实例。初始失败状态和清理错误分别记录，不能拿 stop 的后续错误覆盖最初 init 失败。

App 接法确定为：register_platform 初始化平台，register_components 调用 prepare，bind_handles 的应用包装函数先绑定用户资源再 configure。若后续应用启动步骤失败，应用统一调用 shutdown；生成器不编辑应用 main，也不假定框架会自动回滚用户 manifest 步骤。

### 23.4 IR 与 schedule 的冻结结构

`schemas/blueprint-ir.schema.json` 与 `schemas/schedule.schema.json` 使用版本 1；它们是 M1/M2 必须交付的 schema，不再以“任意字典”替代。JSON DTO 采用以下闭合结构，字段没有省略号或可执行表达式：

```ts
interface TaskConfigView {
  period_ms: number;
  deadline_ms: number;
  budget_us: number;
  criticality: 'best_effort' | 'normal' | 'safety';
  overrun_policy: 'record' | 'skip_next' | 'fail_tick';
  callback_failure_policy: 'fail_tick' | 'pause_task' | 'record';
}
interface ResolvedSlotView {
  id: string;
  owner: PortRef;
  module: string;
  value_type: DataType;
  name: string;
  initial: ScalarValue | null; // record 的 null 表示 C 零初始化，不表示空指针
  observable: boolean;
  writable: false;
  storage: 'static';          // 首版固定；优化需要版本化扩展
  consumers: string[];        // link IDs
}
interface ResolvedTopicView {
  id: string;
  name: string;
  mode: 'latest' | 'queue';
  payload_type: DataType | 'void';
  publisher: string;
  subscribers: string[];
  capacity: number;           // latest 固定为 1
  overflow: 'reject' | 'drop_newest' | null; // latest 为 null
}
interface ResolvedTaskView {
  id: string;
  module: string;
  config: TaskConfigView;
  owned_nodes: string[];
}
interface ResolvedBindingView {
  node_id: string;
  phase: 'init' | 'run' | 'stop';
  binding: FunctionBinding;
  signature: { return_type: string; params: string[] };
  signature_hash: string;
  headers: string[];
}
interface ResolvedRecordView {
  id: string;
  c_type: string;
  header: string;
  fields: { name: string; c_type: string; value_type: DataType }[];
  signature_hash: string;
}
interface ResolvedContextView {
  node_id: string;
  c_type: string;
  header: string;
  fields: { name: string; c_type: string; value_type: DataType }[];
  initial: Record<string, ScalarValue>;
}
interface ResolvedGraphView {
  version: 1;
  nodes: ResolvedNodeView[];
  bindings: ResolvedBindingView[];
  contexts: ResolvedContextView[];
  records: ResolvedRecordView[];
  slots: ResolvedSlotView[];
  topics: ResolvedTopicView[];
  tasks: ResolvedTaskView[];
}
type ActivationView =
  | { kind: 'event'; source: PortRef }
  | { kind: 'any_current'; slot_ids: string[] };
interface InputReadView {
  port: string;
  slot_id: string;
  read: 'current' | 'previous';
}
interface PlanStepView {
  id: string;
  node_id: string;
  gate: ActivationView;
  inputs: InputReadView[];
  outputs: string[];          // slot IDs，由 owner 映射回输出端口
  success_event: PortRef | null;
  op:
    | { kind: 'call'; binding_phase: 'run' }
    | { kind: 'branch'; condition_port: 'condition'; on_true: PortRef; on_false: PortRef }
    | { kind: 'publish'; topic_id: string }
    | { kind: 'poll'; topic_id: string; inbox_id: string }
    | { kind: 'native'; implementation: string }
    | { kind: 'algorithm'; implementation: string };
}
interface StateRegionView {
  id: string;
  initial_state: string;
  states: string[];
  events: string[];
  transitions: {
    id: string;
    from: string;
    to: string;
    event: string | null;
    priority: number;
  }[];
}
interface InitTaskView {
  id: string;
  entry: PortRef;
  previous_captures: string[];
  steps: PlanStepView[];
}
interface TaskPlanView {
  id: string;
  module: string;
  config: TaskConfigView;
  entry: PortRef;
  previous_captures: string[];
  inboxes: { id: string; subscriber_id: string; topic_id: string }[];
  state_regions: StateRegionView[];
  steps: PlanStepView[];
}
interface ResourceReportView {
  known_payload_bytes: number; // 不是包含全部 ABI 对齐/元数据的总 RAM
  unknown_items: string[];
  task_count: number;
  slot_count: number;
  channel_count: number;
}
interface ExecutionPlanView {
  version: 1;
  input_fingerprint: string;
  task_order: string[];
  tasks: TaskPlanView[];
  initialization: {
    module_order: string[];
    modules: {
      module: string;
      binding_order: string[];
      task_init: InitTaskView | null;
    }[];
  };
  shutdown: string[];         // 初始化清单的反序候选；运行时只清理成功标记项
  channels: ResolvedTopicView[];
  resources: ResourceReportView;
}
```

补充结构约束同样必须进入 schema/validator：

- step ID 固定 `step/<node_id>`；初始化/周期归属唯一，不能跨两个任务重复同一 step。
- call 的 binding 从 graph.bindings 的 `(node_id, phase)` 精确查找；不能把任意函数名写在 plan 中绕过验证。
- 一条 step 有激活 gate 且所有 current 输入 fresh 才执行。branch 的 success_event 为 null，**只发**选择的 on_true/on_false；没有匹配激活时不发任何令牌。
- implementation 必须命中内置实现表及其版本，不能作为 import、文件路径或模板文本。
- 状态组在解析时将 branch 路径折叠成 event/默认转移，排序按 priority/terminal link ID；plan 不再调用 state.branch 函数。
- 上述状态集合/初始化模块顺序与普通 steps 均是具有语义的序列；emit 后不再任意排序。字段顺序只用于稳定 JSON，不替代 schema。
- graph.nodes 中的端口、props（已应用默认值）、graph.contexts/records/bindings 才是 codegen 的配置输入，编译器不得再回查原始 model。原生/算法使用编译器已版本化实现表，不动态加载描述符里的代码。
- record.fields 中只允许可验证的标量/嵌套 record；固定数组和复杂布局先拒绝。Context 不作为通信载荷；生成类型的合法范围由索引事实校验。
- graph.tasks 与 plan.tasks 仅包含周期任务；task.init 在 initialization 中表示。node.task_id 可以指向周期 task ID 或 initialization.task_init.id；不得给 init 伪造 period/config。Context 首版只允许可验证的标量/嵌套记录字段，初值仅覆盖直接标量；不在生成 context 中注入 HAL 指针或共享上下文。
- IR 不保存原始 JSON Pointer/绝对路径；运行诊断通过独立 SourceMap 关联当前源模型。

M2 golden 必须将 §8.3 的 sensor_demo 实例化为上述完整结构，并实际 Host 编译执行 §8.3 的 9/10/20/45 ms 行为；分支/消息/状态 fixture 在 M3 加入。当前文档只定义格式，没有伪造某份尚未生成的 golden 摘要。

### 23.5 平台 profile、工程构建配置与 runtime ABI

**确定选择：** 平台能力、可入库工程配置、机器路径分开；首个正式实现 profile 为 host_default。F103/G431 的原有构建工具保留，只有对应适配门禁通过后发布新 profile。

| 对象 | 存放 | 必须信息 |
|---|---|---|
| PlatformProfile | 安装包 profiles/<id>.json，不能由项目覆盖同名 ID | version/id/kind、C 标准、目标标识、类型约束、runtime feature 宏、资源上限、supported_backends、能力与锁定配置 |
| ProjectBuildSpec | efw.json/build | backend、compiler_id、configuration、defines、extra_include_roots、project_file（Keil） |
| LocalToolchainConfig | .efw/local.json，忽略入库 | compiler_id 到本机可信程序绝对路径/SDK 根目录的映射；无任意 shell 脚本 |
| EffectiveBuildContext | loader 解析输出，不由用户手写 | 每 TU 的实际宏/include/目标参数、编译器版本/目标、SDK 内容指纹与 canonical hash |

- host_default 使用 C11、host_cmake、compiler_id=`host_cc`、configuration=`Debug`；build 缺失时等价于这组默认值。未配置本机 compiler 时仅从已知工具名单探测，不执行项目指定的字符串命令。
- STM32 必须指定 build；首批 backend 保持 keil，project_file 为原 .uvprojx 的安全相对路径，configuration 必须命中真实 Target，compiler_id 使用 `keil_ac6`。AC5 元数据可导入但不宣称支持当前 C11 runtime，未增加相容后端前报 EFW0340；不从显示用 platform.toolchain 文本猜编译器。
- PlatformProfile 的资源上限、特性开关由 profile 提供；有效值还要受编译期 EFW_MAX_* 与目标尺寸门禁约束，二者冲突检查失败。
- platform.source_roots/scan_roots/include_roots 继续定义工程路径；build.extra_include_roots 仅补充。defines 是键值声明，不接收带空格的 shell 参数串。
- profile 锁定宏与项目定义冲突时报错。Keil 工程中的实际 TU 宏/include/编译器版本必须与 EffectiveBuildContext 一致；无法一致时拒绝 build/check，不在索引阶段假用另一套宏。
- 命令以参数数组和 shell=false 启动；禁止项目注入 compiler plugin、响应文件、任意可执行钩子。SDK 外部绝对路径只存在 local 配置，不写进模型/产物；指纹记录规范化逻辑名与内容摘要。
- generated CMake 只枚举受管理的生成源码和已确定的用户源码，不递归编入目录中未知旧 generated 文件。Keil 源文件列表修改提供人工确认清单，不自动改用户工程。
- `runtime_abi` 固定为契约标识 `efw-blueprint/2`，表示本文依赖的 API/descriptor 形态；它不是当前框架已存在的版本宏。
- lock 另存 `runtime_source_hash` 和 `effective_build_hash`：前者覆盖所用 EFW 头文件/源码，后者覆盖实际工具链/特性/SDK 配置。不能只比较一个 ABI 字符串就认为实现、编译宏和大小相容。
- profile/runtime/source/选项都进入 input_fingerprint。构建时用生成 static assertions 校验实际标量宽度及 buffer-size 上限；ELF/MAP 才是实际 RAM/Flash 证据。
- Host 与 MCU 的 ABI 不相同；普通 C char/long 的宽度与符号性不可从名字假定。无法按目标上下文归一到模型标量时报 EFW0212，建议使用 intN_t/uintN_t。
- build 执行前后都核对输入与 lock；工具内写操作与 build 共用项目写锁。外部修改一旦检测到，本次结果标为 STALE_GENERATED，不能发布。首版 Keil 构建不因此宣称解决了任意外部进程竞态或 ELF 完全可复现。

### 23.6 超时、幂等提交、恢复与项目锁

**确定选择：** 对所有修改模型/布局/生成区的高层操作使用 operation_id；token 检查快照，operation_id 识别一次写操作，两者不能混用。

- operation_id 为调用方创建的 UUID v4 文本，生成器/编译产物不包含它；RPC request id 也不是 operation_id。
- 适用 blueprint.save、generate.commit、project.migrate.commit。低层 file.write 沿用 revision 机制，响应丢失后先 file.read 核对；调用方不能盲目重发旧 revision。
- 同一项目、同一 operation_id 绑定唯一 method + 完整业务参数摘要（不含 RPC request id）。相同参数重放；不同 method/参数返回 CONFLICT，不执行写入。
- 操作记录放 `.efw/operations/<operation_id>.json`，项目路径安全校验与大小上限同样适用；不入库、不混进生成 hash。
- 状态固定 `prepared/committing/committed/rolled_back/blocked`。prepared 起即有 journal/请求摘要；committed 记录完整原始返回结果。写入前失败无业务文件副作用，可返回原错误。
- `project.operation.get` 返回下方 DTO。not_found 只说明没有持久写入记录，不能由 UI 猜成“远端一定从未收到请求”；调用者可以同一 ID/参数重试。

```ts
interface ProjectOperationView {
  operation_id: string;
  method: 'blueprint.save' | 'generate.commit' | 'project.migrate.commit' | null;
  state: 'not_found' | 'prepared' | 'committing' | 'committed' | 'rolled_back' | 'blocked';
  result: Record<string, unknown> | null;
  error: { code: string; message: string } | null;
}
```

- 重放 committed 必须在 token 新鲜度检查之前识别，否则成功提交后的同 token 会被错误地当作新操作。返回的是**历史结果**，不表示此后模型仍未改变。
- 同 ID 的 prepared/committing 请求不并发执行第二次，返回 TRANSACTION_PENDING 并附 operation_id；rolled_back 重试返回原错误，修正输入后必须用新 ID。业务参数在首次有效接收后即绑定 ID，即使预检失败也记录 rolled_back；无法解析请求或非法 UUID 的 BAD_PARAMS 不创建记录。
- records 首版不自动清理，不按时间过期；上限 1000 条且累计 128 MiB，开始新操作前预留结果/journal 空间，超限返回 TOO_LARGE 并提示备份/清理，不悄悄删除幂等依据。重放已有结果不受新增记录门禁阻拦；未来清理工具需独立规定重试窗口。
- 客户端 timeout/disconnect 只取消等待，不取消正在执行的写操作；用同一 operation_id 查询或重试。首版不提供 commit.cancel，也不把 HTTP AbortController 等同后端取消。
- build.run 是会话而非文件提交；断开 UI 不杀构建，事件/输出可按 session 关联。独立取消构建不在首版方法表，缺能力明确显示不支持。
- 崩溃恢复默认**向旧状态回滚**：prepared/committing 且没有 committed 标记时，用 journal 逐项核对，只在文件等于记录的 before/after 状态时恢复旧值；包括 lock 已替换但最终标记未完成的情况。
- 遇到第三方内容不等于 before/after，状态 blocked，返回 TRANSACTION_PENDING，停止自动覆盖。给出受影响相对路径和保留的备份，需人工解决。
- committed 标记已持久化后不回滚；即使响应丢失也返回原结果。备份清理可以在完成标记之后恢复执行，不改变已提交状态。
- 恢复记录包含文件创建/删除/替换、旧内容与摘要、新摘要和结果；模型/布局保存、迁移和生成使用同一事务引擎，只是最终提交文件集合不同。
- 所有项目写入（含 file.write/source.property.set）与 build 使用同一跨进程排他锁。锁放项目共享 `.efw/write.lock`，用排他创建取得，不能只用 Python RLock 或只识别自己的 PID。
- 锁记录 owner 平台/进程信息；Windows/WSL 或无法证明 owner 已退出时不自动抢锁。过期锁先验证 owner/事务，再由显式恢复流程处理，禁止简单按时间删除。
- 索引缓存可独立更新，但不能修改已经传给编译器的快照。写操作事务完成前 build/open 的业务文件读取拒绝混合代状态；operation.get 仍可读取持久状态。

### 23.7 首版观测接口及 LiteTune 边界

**确定选择：** 先生成离线可审计的观测清单和镜像身份；在线适配只读，不添加未经验证的参数事务协议。

- `efw_generated_input_fingerprint()` 返回静态、以 NUL 结尾的 64 位十六进制 SHA-256 文本；返回指针只读，贯穿镜像生命周期。
- `generated/observables.json` 必含 version=1、input_fingerprint、points 数组；points 的字段为 id、kind（slot/parameter）、value_type、owner、transport_alias、writable=false。record 槽位保留描述，但首版不自动展开成 scalar 调参项。
- transport_alias 固定为 `s_` 或 `p_` 加稳定 ID SHA-256 的前 20 个十六进制字符；编译时检查冲突。不能把完整 slot ID 截断到当前 EFW_DEBUG_NAME_MAX_LEN 而产生重名。
- 启用 EFW debug 时只对支持的标量使用现有 `efw_debug_register_custom()` 注册只读点。超过 EFW_MAX_DEBUG_POINTS 或别名长度限制则能力检查/配置失败，不静默漏点。
- 所有实时值只由 Scheduler owner 更新；控制面读取应在单 pump 安全边界复制快照，不能从串口 ISR 随意读取多字段记录。首版 UI 不承诺每个点具有独立采样 timestamp/freshness，未提供元数据就显示 unavailable，不能用主机收到时间冒充 MCU 采样时间。
- LiteTune 继续使用已实现的 0.5.0 REGISTER/PARAM_GET/PARAM_REPORT。PARAM_SET 对这些 generated 只读点返回 DENIED；不调用 register_writable 假装支持批次写入。
- 在线关联前必须确认镜像身份。确定新增可选应用命令 `blueprint.identity`：零长度请求；成功响应 payload 恰好 64 个 ASCII 十六进制字节，不带 NUL，使用现有 CMD_REQUEST/CMD_RESPONSE 帧和既有状态码。目标适配未注册该命令时 online identity 能力关闭，UI 只显示未关联，不猜设备名即镜像身份。
- 命令 ID 由实际命令注册描述返回，不硬编码跨镜像整数；点的 numeric param_id 同样以当前注册结果与 alias 对应，不能从 slot 顺序臆造。
- 身份只是配置匹配校验，不是设备认证/刷写授权。无身份命令的旧镜像仍可用原有独立工具观察，但不能被 Studio 标为当前蓝图的实时事实。
- 本文不新增 serial.connect 或波形订阅 RPC；首版 Studio 只展示离线观测清单。M6 如产品化串口会话，必须先补齐 §24 的独立接口契约。

### 23.8 统一选项、摘要与接口边界

- check_project/compile_project 共同接受 CompileOptions；RPC blueprint.check 和 generate.preview 也接受同一 options，省略等价于显式默认值。首版 optimize_slots=true 直接报 EFW0340。
- semantic_hash 的规范化过程只做 schema 规定默认值、ID 集合排序和对象键排序，排除 extensions/layout；source_index/provider 的可信事实与 effective_build_hash、runtime_source_hash 等再进入 input_fingerprint。
- JSON canonicalization 确定采用 RFC 8785 JCS：request_hash 对当前 model 做 JCS，不重排数组；semantic_hash 先做上述语义规范化，再做 JCS。非法 schema 但属于合法 JSON 数字范围的输入仍有 request_hash；所有请求数字必须 finite，整数限安全范围 ±(2^53−1)，负零规范为零，拒绝重复 JSON 键。Python 不得直接拿 json.dumps(sort_keys=True) 的 float 格式代替 JCS。
- 所有摘要统一小写、完整 SHA-256；file revision 保留现有短格式，仅用于编辑冲突，不能充当固件完整身份。
- stdio/HTTP/IPC 业务 DTO 共用同一序列化器；传输各自的 request id 由桥配对，不能作为业务状态或幂等键持久化。
- 首版请求 JSON 上限 8 MiB、单响应 32 MiB、token 解码后 envelope 上限 1 MiB；图上限 4096 个组件/16384 条边，数据端口每方向最多 16 个。profile/运行时容量只能进一步收紧；超过限制返回 TOO_LARGE/EFW0500，不截断成一张看似合法的小图。
- 限制针对解码前字节/JSON 层级等实际处理阶段落实；未知方法 BAD_METHOD、未知参数 BAD_PARAMS，不静默忽略拼错的请求字段。
- 工具新写入/生成文本固定 UTF-8/LF；已有用户源码按原始字节取 SHA-256，解码 UTF-8 时不改写 CRLF，不能为了摘要统一偷偷重存源码。不支持的编码明确诊断并保留原文件。hash 用 JCS 字节且不追加换行，供人阅读的 JSON 文件可另用固定缩进和末尾换行，两者不能混为同一个字节摘要。C 数字拒绝非 finite，整数按数据类型范围校验。跨语言 canonicalization 用共享 fixture 逐字节验证，前端不自行计算 authoritative semantic_hash。

---

## 24. 定稿后的复查结果与剩余事项

复查日期：2026-11-14。范围是文档/接口一致性与当前代码边界，不代表 v2 schema、生成器或目标硬件已通过验收。

### 24.1 已关闭的选择

| 上轮问题 | 本轮结果 | 依据 |
|---|---|---|
| 通用组件是否锁死 f32 | 不锁死；实例显式 data ports，预设冻结 | §23.1 |
| C 解析可信度与 Clang | 真实目标预处理 + AST；regex 仅发现；Clang 不作为首版强依赖 | §23.2 |
| 多模块启动依赖 | init_after DAG；prepare/bind/configure 分阶段 | §23.3 |
| IR/执行计划只有字段名 | 补闭合 TS 结构与 schema 交付要求 | §23.4 |
| profile 与本机工具路径混在一起 | 安装包 profile/工程 build/local 配置分开 | §23.5 |
| 提交响应丢失与重试 | operation_id、持久结果、查询、幂等重放、回滚优先 | §23.6 |
| 观测/在线参数超出旧协议能力 | 首版只读；明确身份命令；在线写入不冒充已定协议 | §23.7 |
| check 与 compile 选项不一致 | 同一 CompileOptions 与 fingerprint | §23.8 |
| 状态机执行机制归谁 | 归 Studio 生成器内联生成 C，不依赖 `efw_sm_*`；库模块去留另行决定 | §4.4 |

### 24.2 仍未冻结的扩展设计（不阻塞 M1/M2）

| 编号 | 尚未确定的内容 | 首版处理 | 必须在哪个阶段关闭 |
|---|---|---|---|
| U1 | 在线参数批次格式、应用生效 ACK、重放/超时/跨任务协调 | generated 参数只读；拒绝 writable=true | M6 在线写入开启前，需独立 LiteTune 兼容性设计 |
| U2 | Studio 串口会话、重连、订阅/背压、波形采样元数据 RPC | 不提供 serial/波形方法，只展示离线 observables | M6 在线观测产品化前 |
| U3 | PID/ramp/rate_limit 等全部蓝图节点的精确单位、复位/饱和语义与重叠裁剪 | 未发布节点 EFW0340；默认不启用 | M6 对应节点加入前，以现有 C 实现与数值测试定稿 |
| U4 | 通用 merge/selector、queue 广播、多发布者、ISR topic、entry/exit actions、多任务模块、L3 | 明确不支持，不能借 extensions 启用 | 单独新版本/能力设计 |
| U5 | flash/hil 的完整参数、设备选择、镜像审批与授权流程 | 不新增硬件动作，复用原工具需独立授权 | M7 集成前 |

这些是明确延期的产品扩展，不允许在基础编译器里留下返回成功的占位接口。若用户将其中一项提升为首版必需，必须先修改最小范围和阶段验收，而不是口头追加。

### 24.3 尚需验证而非重新选架构的事项

| 编号 | 待取得的证据/具体值 | 如何关闭 |
|---|---|---|
| V1 | JSON Schema/TS/Python 类型生成工具的兼容补丁版本 | M1 在 Python 3.10 与现有 Node 环境跑生成/类型正反例后锁入两个 lockfile；本次不凭空编造版本 |
| V2 | component_binding_demo 与 F103 的真实迁移等价性 | 生成候选/时序差异；Host fixture + 原构建入口验证；Context 转换副作用仍可形成明确 blocker |
| V3 | F103/G431 profile 的精确 TU 宏、SDK/编译器版本、源文件列表与资源预算 | 从真实 Keil/CubeMX/目标构建读取并记录；未完成的 profile 不出现在 supported capabilities |
| V4 | 当前 framework 在目标编译配置下满足所用 descriptor/生命周期/sizeof 契约 | Host/C11 和目标编译断言，生成适配器 owner/回滚行为测试；不改 C ABI 掩盖失败 |
| V5 | 文件事务在 Windows、WSL、挂载盘的崩溃恢复与排他锁行为 | 逐阶段故障注入及跨进程/跨宿主验证；不以单文件 replace 测试代替 |
| V6 | LiteTune 只读注册/identity 命令与真实镜像行为 | M6 命令注册、别名映射、权限与错误码回归；未实现时仅保留离线观测 |

### 24.4 本轮一致性修正与开工结论

- 改正“所有 adapter 固定 f32”导致 void/多输入绑定无法表达的问题；保留稳定端口身份，不回退名字碰撞。
- 改正 configure 放在 handle 绑定前的问题；启动失败后本 epoch 不重试，避免重复初始化硬件和 stop。
- 改正把当前 LiteTune sync_all 描述成每任务参数批次事务的问题；首版只读，扩展有明确门禁。
- 改正新 token 检查会误拒绝成功重试的问题；先查 operation_id 原结果，再校验新操作输入。
- 改正 check/compile 选项、semantic/request hash、build/runtime 指纹边界不完整的问题。
- IR 新增的类型必须与已有 CheckResponse 互相匹配；closed schema、TS/Python 生成与跨语言 fixture 是下一阶段交付，不是本次文档已经提供的实现。

**结论：基础编译闭环的架构选择已关闭，可以按 M0/M1→M2 开工；仍未确定的是 U1–U5 扩展接口，不应阻塞首版。V1–V6 属于必须获得的真实验证证据，不能用文档“已确定”替代。**
