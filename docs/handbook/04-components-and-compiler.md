# 04 组件与编译链

[返回文档库](../README.md) · [上一章：目标平台](03-target-platform.md) · [下一章：服务与状态](05-service-and-project-state.md)

## 1. 组件不是只有一个 JSON

一项能力从核心走到画布，要经过四个明确契约：

| 契约 | 内容 | 事实源 |
| --- | --- | --- |
| C 能力 | 可调用 API、状态与数据结构、初始化和执行约束 | `efw/include/efw/` 及实现 |
| 能力映射 | 能力与组件的对应关系，是否全部/部分暴露或 deferred | `efw/capabilities.json` |
| 组件描述 | 类型 ID、role、分类、说明、端口、属性、绑定/实现契约 | `component_registry/**/*.json`，工程 `.efw/components/*.json` |
| 执行实现 | 如何解析、形成计划、生成 C 并调用受信任实现 | `compiler/providers.py`、`algorithms.py`、`resolve.py`、`schedule.py`、`codegen.py` |

因此新增一个描述符不等于已经完成运行支持。反过来，EFW 有某个算法 API，也不等于画布中已经存在完整可执行的组件。

根目录 `component_registry.json` 目前仍提供部分 UI 展示、属性和函数绑定映射；它不是 compiler 加载组件的主清单。维护时必须留意这份投影与详细描述符的重复信息，不能再扩散出第三份手写子集。

## 2. 当前组件的几种执行方式

`role` 描述组件角色；解析后的 `execution_kind` 决定执行语义，两者不要混为一谈。

| 类型/示例 | 如何执行 | 注意事项 |
| --- | --- | --- |
| `module`、`task.init`、`task.tick` | 结构、生命周期和调度入口 | 不是普通用户函数绑定节点 |
| `sensor.custom`、`processor.custom`、`actuator.custom` | `project_binding`，绑定工程 C 函数 | 真实签名必须在源码索引中成立 |
| 多数 sensor/control/ui/telemetry 预设 | 复用绑定模式，表达领域用途 | 组件名字不自动提供完整硬件驱动 |
| 工程自定义 C 组件 | `project_c` / `efw.binding.v1`，声明 sources、headers、entrypoints | 使用受约束的 C 绑定，不执行描述符里的 Python/JS |
| `control.pid`、`filter.moving_average` | `runtime_algorithm`，固定 EFW 实现 ABI | 无需手写 run 绑定；必须满足实现端口/属性要求 |
| `logic.if`、publisher/subscriber | 受编译器支持的 primitive Provider | 不是任意 JSON 都可变成新控制流 |
| 状态机组件 | 编译器生成持久状态区域和迁移代码 | 当前不是直接映射所有 `efw_sm_*` API |
| `hal.gpio_in` | 声明了 native/resource 契约 | 默认目标尚未提供完整对应能力/生成闭环；不能因能看到节点就认为可用 |

在本轮代码中，算法固定实现表仅接入 `efw.pid` 和 `efw.moving_average`。低通、斜坡、编码器速度和姿态互补滤波在能力清单中明确为 deferred；这些算法可以先按 C API 使用，但不能声称已有原生蓝图节点支持。

## 3. 蓝图到底表达什么

### 组件实例

`components[]` 中：

- `id` 是稳定身份，用于连线、生成符号和诊断。
- `type` 引用 registry 中的类型。
- `label` 是展示名称，不是生成 C 标识符。
- `parent` 指明所属 Module/画布层级。
- `props` 是类型定义允许的参数。
- `bindings` 指向真实 C 函数及参数/返回映射。
- `source_dir` 为 Module 限定源码作用域；普通默认按模块目录组织，导入项目也可以显式引用导入扫描根下的目录。

### 端口与连线

端口至少要区分方向、`channel` 和 `value_type`。`event/void` 与 `data/f32` 是不同契约，不能只用“都是一条线”来理解。

- `event` 表达激活、完成与控制路径。
- `data` 表达值传递并参与依赖排序；不是画布渲染装饰。
- 同步数据依赖可以形成执行顺序，但仍需合法任务所有权和激活路径。
- `read=current` 形成即时数据依赖；已实现的 `previous` 在 release 前捕获旧值、不形成同一轮即时依赖。不能将其他未实现表达或槽位优化设想当作已支持。
- 端点必须存在，方向匹配；普通输入、重复连线、fan-in/out、层级、环、可达性都有专门规则。
- 跨模块通信使用 topic 边界，不是任意跨层连线。

以 `examples/blink_demo/efw.json` 为可读基准：`task1` 激活 `sensor1`，读取值经 `proc1` 到 `act1`；数据线与控制线共同表达执行关系。该例实际是确定性的 Host 采样/处理/输出示例，不等于已连真实 LED。

## 4. 从文件到可执行代码

### 第一步：组装快照

`project_session.load_snapshot` 汇总模型、源码内容/摘要、源码声明索引、registry、平台资源、工具链上下文及 Runtime 源码摘要。编译核心消费快照，不自行打开项目文件或维护 UI 缓存。

源码索引负责回答：函数是否有定义？参数和返回类型是什么？record 类型及上下文有哪些字段？条件编译使用了什么上下文？它不承担完整目标 ABI、任意编译器扩展或链接正确性的证明。

还要区分 `discovery` 与 `verified`：解析发现级事实可用于浏览，但不是可生成绑定的充分证据；绑定要求唯一、经过工具链验证的函数定义。因此 UI 能发现某个函数，完整编译仍可能因验证事实不足而拒绝使用。

快照是单次编译的只读输入 DTO，不是对工程目录的原子冻结；并发外部修改的边界见 [服务与工程状态](05-service-and-project-state.md)。

### 第二步：结构与目标校验

Schema 校验模型形状与字段；目标检查确认 `kind/profile/backend` 是已注册组合。结构错误会阻止后续成功结果，不会偷偷回退成旧版模型。

### 第三步：resolve

加载并合并 registry、处理继承和默认值，解析节点/端口/函数绑定/类型/topic/状态区域，并验证对应 Provider 与目标资源能力。

“编辑期 resolve”是轻量草稿元数据路径；这里的完整 compile resolve 则参与全局语义检查。两者作用不同，见服务章节。

### 第四步：schedule

检查依赖、控制流、任务所有权与周期等约束；形成确定的执行计划。图有 error 时不提供可用 plan。最终顺序不由组件数组顺序或画布位置决定。

### 第五步：codegen

按 resolved graph 和 plan 生成 C、槽位、IR、schedule 及相应构建接入文件。典型文件包括：

- `generated/efw_app.c`、`efw_generated.h`：应用与运行入口。
- `generated/efw_slots.c`、`efw_slots.h`：类型化数据存储。
- `generated/blueprint.ir.json`：已解析图。
- `generated/schedule.json`：执行计划。
- Host 对应的构建接入文件。

不同目标和用户 `main` 情况会影响构建产物；不要靠固定文件数量判断生成成功。生成代码接入公开 App/Task API，不应再建立第二套手写 pump。

**check 成功不保证 codegen 成功。** 部分 ABI/参数数量、context 和端口形参映射检查仍在代码生成阶段，因此已有 plan 仍可能在 preview 时报错；生成成功又不等于目标 C 编译、链接或实际运行成功。

## 5. 两个必须读懂的实例

### 5.1 custom 函数绑定

在 `examples/blink_demo` 中对照 `efw.json` 与 `src/`：

1. `sensor1` 的 run 绑定 `read_light`。
2. 返回值映射到 `value` 输出。
3. `processor` 参数来自 `in`，返回值映射到 `out`。
4. `actuator` 消费输入，返回 `void`。
5. 编译器通过实际源码核对签名；函数名相同但类型错误也不会通过。

`run_fn` 等 UI 属性只是编辑映射的一部分，实际编译绑定应以 `bindings` 契约为准；不能只填一段看似正确的字符串就假定已绑定。

### 5.2 核心 PID

`component_registry/algorithms/control.pid.json` 指向 `efw.pid`：

- `setpoint`、`feedback` 是必需 `f32` 输入；`feedforward` 可选。
- `output` 是限幅后的 `f32` 输出，另有 `run/done` 控制端口。
- 参数包含 `kp/ki/kd/kff`、限幅和抗积分饱和。
- 时间步长来自所属任务周期，不是任意 UI 刷新频率。
- `compiler/algorithms.py` 声明固定实现端口 ABI，生成器调用 EFW 算法实现。

不要通过新建一个随意 `implementation` 字符串来调用任意核心函数。新增受信任实现需要明确 ABI、解析/计划/生成支持及测试，见开发章节。

## 6. 工程组件与内置组件

内置组件属于仓库公共能力。工程组件位于 `.efw/components/`，可以保存特定工程的适配器、预设或引用已接入的算法实现：

- 使用新 ID，不能覆盖内置组件。
- 算法通过 `implementation_ref` 引用受信任实现。
- `project_c` 声明受约束的工程内 sources/headers 和函数入口。
- 描述符检查不持久化；保存/删除走 `component.*` 接口，支持可选 revision 比较。客户端应传读取到的 revision，不能假定省略 revision 仍能防止丢失更新。
- 不直接编辑生成 C；共享实现放在用户源码或核心库对应层。

工程组件不应为了复用而复制一份 EFW 算法内核。能力扩展与“给已有实现换参数/端口展示”是不同任务。

## 7. 支持状态如何读

- `exposed`：能力已映射组件；仍需满足目标与工程配置。
- `partial`：只暴露子集或使用了不同适配方式，必须读 note。
- `studio`：结构、控制流或绑定辅助，不宣称对应某个 Runtime 注册对象。
- `deferred`：明确尚未接入；不能出现在可用组件中冒充已实现。

能力审计验证组件映射、分类、说明与来源路径，但它本身不等价于“自动发现所有公开 C 符号并证明全部 ABI 正确”。后者仍需实现和编译测试。

## 代码与测试入口

- `efw_studio/compiler/registry.py:110`、`:129`、`:549`：类型定义、执行种类和加载。
- `efw_studio/compiler/providers.py:75`、`:124`：Provider 和支持选择。
- `efw_studio/compiler/algorithms.py:27`：固定算法实现 ABI。
- `efw_studio/compiler/pipeline.py:201`、`:249`：check/compile。
- `efw_studio/compiler/codegen.py:117`：主要产物。
- `efw_studio/project_session.py:77`：快照入口。
- 回归：`tests/compiler/test_registry.py`、`test_resolve.py`、`test_schedule.py`、`test_algorithm_components.py`、`test_capability_audit.py`、`test_providers.py`、`tests/golden/`。
