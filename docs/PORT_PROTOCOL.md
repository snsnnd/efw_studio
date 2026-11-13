# Port Protocol v1

蓝图的每条连线都必须经过统一的端口契约（`PortContract`）校验。注册表、模块派生槽位、C 函数绑定和 Topic 总线都使用同一套规则。

## 1. PortContract

端口契约的最小字段是：

```json
{
  "name": "reading",
  "channel": "data",
  "value_type": "f32",
  "label": "读数"
}
```

- `name`：同一个组件内唯一；只用于蓝图连线引用。
- `channel`：`data` 或 `event`。
- `value_type`：载荷类型。当前支持 `void`、`bool`、`i8`、`u8`、`i16`、`u16`、`i32`、`u32`、`f32`，以及保留格式 `struct:<id>`。`unknown` 只表示 C 类型尚未映射，不能参与连线。
- `label`：只用于界面显示，不参与兼容性判断。

方向由端口所在的数组决定：`inputs` 是输入，`outputs` 是输出。`PortContract` 本身不重复保存方向。

## 2. Channel

### data

`data` 表示有值的数据流，例如传感器读数、PID 目标值和执行器输入。

- 输入只能连接输出。
- 两端 `value_type` 必须完全相同。
- v1 不做隐式转换，例如 `i32` 不自动连接到 `f32`。
- 单个输入默认只能有一个来源。

### event

`event` 表示离散消息流，可以是无载荷触发，也可以携带一个值或结构体。

- 无载荷事件使用 `value_type: "void"`。
- 有载荷事件使用实际的 `value_type`。
- 两端的 `value_type` 也必须完全相同。
- v1 不定义事件合并、丢弃、重放和优先级策略。

## 3. Standard Types

| C 类型 | Port 类型 |
| --- | --- |
| `bool`、`_Bool` | `bool` |
| `char`、`int8_t` | `i8` |
| `unsigned char`、`uint8_t` | `u8` |
| `short`、`int16_t` | `i16` |
| `unsigned short`、`uint16_t` | `u16` |
| `int`、`int32_t` | `i32` |
| `unsigned int`、`uint32_t` | `u32` |
| `float` | `f32` |
| `void` | `void` |

暂不自动推断 `double`、指针和复杂 typedef，这些类型先标记为 `unknown`。复杂消息使用 `struct:<id>`，后续由消息 schema 定义其字段布局。

## 4. Component Rules

静态组件必须在注册表中声明每个端口的 `channel` 和 `value_type`。当前基础契约如下：

| 组件 | 端口类型 |
| --- | --- |
| `hal.gpio_in.value` | `data/bool` |
| `task.tick.tick` | `event/void`，目标平台调度源 |
| `sensor.custom.run` / `done` | `event/void`；`value` 是 `data/f32`，绑定 C 函数后继承返回类型 |
| `processor.custom.run` / `done` | `event/void`（可选手动/异步控制）；数据输入继承 C 参数类型，数据输出继承返回类型 |
| `actuator.custom.run` / `done` | `event/void`（可选手动/异步控制）；数据输入继承 C 参数类型 |
| `event.publisher` / `event.subscriber` | `event/<payload_type>` + `data/<payload_type>` 载荷端口；subscriber 另有 `poll: event/void` |
| `event.topic` | `event/<payload_type>` + `data/<payload_type>` 载荷端口 |

## 5. Execution Control

周期任务是执行链的起点，不是普通数据处理函数：

```text
task.tick.tick
        -> sensor.run
sensor.value (data)
        -> processor.in (自动执行)
processor.out (data)
        -> actuator.in (自动执行)
```

- `task.tick` 只声明目标平台调度入口，v1 不绑定 `run_fn`。
- `sensor.run` 启动一次采集；同步函数的数据边同时是执行依赖，数据到达后自动调用下游函数。
- 生成器把已暴露函数连线展开为普通 C 函数直接调用，并按 event/data 依赖顺序排列；蓝图不生成函数名字符串、反射或动态函数指针。
- `run`/`done` 可用于异步设备、手动重跑或显式控制，但同步处理链不需要重复连接它们。
- 本模块内部的控制连线不经过 Topic；Topic 只用于跨模块消息路由。

## 6. C Function Binding

语义卡片绑定 C 函数后，函数签名成为端口契约的一部分：

- 函数参数按声明顺序生成语义卡片输入端口。
- 参数 C 类型映射为输入端口 `value_type`。
- 函数实现上方的 `@efw.property name=... type=...` 声明可编辑源码属性；Studio 修改属性时直接更新函数体中的唯一字面量赋值，生成代码不注入重复的运行时参数。
- 返回值 C 类型映射为输出端口 `value_type`。
- `void` 只能用于无载荷事件或没有值的函数结果，不能作为 `data` 端口类型。
- 无法映射的 C 类型必须产生诊断，不能静默当成兼容类型。

组件注册表可以为语义组件声明固定的 `function_binding` 模板：

```json
{
  "property": "run_fn",
  "parameters": "data_inputs",
  "return": "data_output",
  "output": "out"
}
```

- `property`：组件属性中保存函数名的字段。
- `parameters: data_inputs`：函数参数按声明顺序生成数据输入端口，端口名使用参数名。
- `return: data_output`：函数返回值刷新指定数据输出端口的 `value_type`。
- `return: void`：组件不消费返回值，绑定函数必须返回 `void`。
- `output`：固定语义输出端口名；它不会随函数名或返回值名称变化。
- `context: first_record_pointer`：函数第一个命名记录类型指针是组件上下文，不生成数据端口；函数体中的 `ctx->field` 访问会显示在属性面板。

这样新增组件只需在前后端注册表中声明组件端口、属性和绑定模板，不需要修改 C 解析器。函数实现和签名进入 `.efw/index/` 源码索引：打开项目优先读取缓存，修改文件后后台增量刷新；分析和生成前会等待索引新鲜。函数体变化无需更新 `efw.json`，签名变化则会重新校验所有连接。

上下文字段分为两类：注册表已有的字段（例如 `scale`）是组件配置；未注册但存在于上下文结构体中的字段（例如 `last_value`）按运行时状态显示。当前解析只报告读写访问，不把运行时值写回 `efw.json`。

## 7. Topic and Module Boundary

Publisher/Subscriber 是模块内部端点，Topic 是上层蓝图中的路由总线：

```text
模块 A.publisher.event   -> topic.pub       -> 模块 B.subscriber.out
模块 A.publisher.payload -> topic.payload   -> 模块 B.subscriber.payload
```

- `event.publisher` 输入事件和可选的数据载荷；`event.subscriber` 输出事件和数据载荷。
- Publisher 的 `payload_type` 派生为父模块的 `publish_<id>` 事件输出和 `publish_<id>_payload` 数据输出。
- Subscriber 的 `payload_type` 派生为父模块的 `subscribe_<id>` 事件输入和 `subscribe_<id>_payload` 数据输入。
- `event.topic` 同时转发事件和数据载荷；两条边的 `topic` 与 `value_type` 必须匹配。
- `event.subscriber.poll` 必须由所属模块的 `task.tick` 驱动；subscriber 在自己的调度周期消费 topic mailbox，不在 publisher 的调用栈内同步执行。
- 模块事件槽位不能直接互连，必须经过 `event.topic`。
- Topic 名称和 `value_type` 必须同时匹配。
- v1 支持一个发布者向多个订阅者广播；一个 Topic 的多发布者策略暂不开放。

## 8. State Machine Runtime

状态机不是一次性的 `if/else` 树，而是持久化状态变量加事件驱动的 `switch`：

```text
while (1) {
    efw_mode_step();
    ...
}
```

生成器为每个状态机生成状态枚举、当前状态、事件 pending 标志和 `efw_<machine>_post_<event>()` 函数。状态转换只在当前状态的 `switch` 分支中发生，因此 `A -> B -> A` 的回环天然成立；每次 step 最多推进一次，不会在一个 tick 内无限循环。没有 `on` 的转换表示自动转换，适合完成态或默认回落态。

蓝图中，`state.state` 和 `state.branch` 在所属画布与其他组件同层展示；它们的 `machine` 属性标识状态组，`parent` 只用于模块归属。用 `state.state.enter/run` 表示状态边界，用 `state.branch.in/true/false` 表示分支路径：直接把 `state.run` 接到下一个 `state.enter` 生成自动转换；经过分支时，分支属性中的 `true_event`/`false_event` 生成对应的 `on` 事件，留空则生成自动路径。一个状态可以有多个前驱汇入 `enter`，因此分支回落和普通状态回环可以同时存在。

## 9. Validation

模型分析必须检查：

1. 端口存在、方向正确、两端处于同一蓝图层级。
2. `channel` 完全匹配。
3. `value_type` 完全匹配。
4. Topic 总线连接的 Topic 名称一致。
5. 跨模块事件必须经过 `event.topic`。
6. 普通输入端口不能有多个来源；状态机的 `state.state.enter` 明确支持多个前驱。

v1 不提供自动类型转换节点。需要转换时，使用显式的转换组件，避免生成代码时产生隐藏行为。
