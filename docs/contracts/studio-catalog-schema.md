---
contract: studio-catalog-schema
status: draft
created_at: 2026-11-15
scope: efw-studio v1
depends_on: [studio-project-schema]
---

# 组件目录契约（efw/catalog/components.json）

## 1. 定位

组件目录是**类型字典**，回答“有哪些组件可用、每个需要什么、怎么生成”；工程模型回答“我这个工程选了哪几个实例”。两者不可混用：

| | 回答 | 谁维护 |
|---|---|---|
| catalog | 有哪些类型、需要什么 IO、有哪些参数、怎么生成 | 库作者 |
| efw.project.json | 选了哪几个、绑到哪、参数填多少 | 用户 / CLI |

catalog **不描述实例**，因此没有“绑到哪个 HAL”这类信息。

## 2. 位置与源文件结构

对外读取入口固定为 `efw/catalog/components.json`，随库一起演进。该文件是**生成物**：单条组件以源文件维护，聚合文件由工具生成后入库，Studio 仍只读聚合文件，契约与读取路径不变。

```text
efw/catalog/
  manifest.json                  # schema 与 efw_version
  components/<kind>/<id>.json    # 一条组件一个文件，可手工编辑
  components.json                # 生成物：不要手改
```

- 源文件路径必须是 `components/<kind>/<id>.json`；文件名等于组件 id，父目录名等于组件 kind。
- 新增组件只增加一个源文件，不改 `components.json`。
- 生成：`python tools/build_catalog.py`；校验：`python tools/build_catalog.py --check`（仓库门禁已接入）。
- 聚合数组按组件 id 排序，JSON 使用 UTF-8、两空格缩进、LF 与结尾换行。

放库内的理由：

1. 库新增算法或修改宏时，catalog 必须同步，同仓库才能做一致性测试
2. 它是纯数据，不参与编译，不引入构建期依赖
3. studio 只读取聚合文件，不生成、不修改

## 3. 顶层结构

```json
{
  "schema": 1,
  "efw_version": "0.12.0",
  "components": [ /* 条目数组 */ ]
}
```

`schema` 与 `efw_version` 来自 `efw/catalog/manifest.json`；`components` 由源文件按 id 排序聚合，不接受手工插入条目。

## 4. 条目结构

### 4.1 设备类

```json
{
  "id": "sensor.line_tracking",
  "kind": "sensor",
  "title": "循迹传感器组",
  "version": "1.0.0",
  "requires": { "modules": ["hal"], "components": [] },
  "io": {
    "main":  { "roles": ["hal"], "required": true },
    "extra": [ { "name": "irq", "roles": ["hal"], "required": false } ]
  },
  "params": [
    {
      "key": "channels",
      "scope": "config",
      "type": "int",
      "min": 1,
      "max": 8,
      "default": 8,
      "maps_to": "EFW_LINE_TRACKING_MAX_CHANNELS"
    }
  ],
  "emit": {
    "header": "efw/devices/sensor/line_tracking.h",
    "ops_symbol": "efw_sensor_line_tracking_ops",
    "register": "efw_sensor_register"
  },
  "resources": []
}
```

### 4.2 算法类

```json
{
  "id": "algo.pid",
  "kind": "algorithm",
  "title": "PID 控制器",
  "version": "1.0.0",
  "requires": { "modules": ["algorithm"], "components": [] },
  "io": null,
  "params": [
    { "key": "kp", "scope": "instance", "type": "float", "default": 1.0 },
    { "key": "ki", "scope": "instance", "type": "float", "default": 0.0 },
    { "key": "kd", "scope": "instance", "type": "float", "default": 0.0 },
    { "key": "out_min", "scope": "instance", "type": "float", "default": -1000.0 },
    { "key": "out_max", "scope": "instance", "type": "float", "default": 1000.0 }
  ],
  "emit": {
    "header": "efw/compute/algorithm/pid.h",
    "ops_symbol": "efw_algo_pid_ops",
    "register": "efw_algorithm_register"
  },
  "resources": []
}
```

## 5. 字段规范

### 5.1 条目

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `id` | string | 是 | `kind.name`，全小写，`[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+` |
| `kind` | string | 是 | `hal` / `comm` / `sensor` / `actuator` / `algorithm` / `module`；`state_machine` 不是 catalog kind（蓝图原语，见 §5.7） |
| `title` | string | 是 | 面向人的名称 |
| `version` | string | 是 | 语义化版本 |
| `requires` | object | 是 | 依赖的模块与组件 |
| `io` | object/null | 是 | 设备类必填，算法为 `null` |
| `params` | array | 是 | 可为空数组 |
| `emit` | object | 是 | 生成器锚点 |
| `resources` | array | 否 | 需要独占的物理资源声明，`check` 据此校验冲突 |
| `license` / `source` / `author` | string | 否 | 为社区预留，v1 不校验 |

### 5.2 `requires`

| 字段 | 类型 | 说明 |
|---|---|---|
| `modules` | string[] | 需要的模块开关键（与 project schema 的 `modules` 同名） |
| `components` | string[] | 需要的其他组件 id |

`requires.modules` 中列出而被关闭 → `MODULE_DISABLED`。

### 5.3 `io`

| 字段 | 类型 | 说明 |
|---|---|---|
| `main` | object | 主 IO 需求，`null` 表示无主 IO |
| `extra` | array | 附加 IO 需求，顺序有语义 |

`main` / `extra[]` 元素：

| 字段 | 类型 | 说明 |
|---|---|---|
| `roles` | string[] | 允许的句柄类型：`hal` / `comm` |
| `required` | bool | 是否必须绑定 |
| `name` | string | 仅 `extra` 使用，语义名（如 `irq`、`phase_b`） |

catalog 只声明“需要几个、什么类型”，**不声明“绑哪个”**。具体绑定属于工程实例。

`extra` 数组长度是能力上限，实际实例的 `extra` 长度不得超过它，也不得超过库的 `EFW_MAX_DEVICE_EXTRA_IO`。

### 5.4 `params[]`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `key` | string | 是 | 参数名，合法 C 标识符 |
| `scope` | string | **是** | `config` 或 `instance`，**不允许省略** |
| `type` | string | 是 | `int` / `float` / `bool` / `enum` / `string` |
| `default` | any | 是 | 与 `type` 一致 |
| `min` / `max` | number | 否 | 仅数值类型，闭区间 |
| `enum` | string[] | 否 | `type=enum` 时必填 |
| `warn_default` | bool | 否 | 缺省 `true`；为 `false` 时 `check` 不因“等于默认值”给 `PARAM_IS_DEFAULT` 提示（用于默认值本身有意义的参数，如 `port=A`） |
| `unit` | string | 否 | 展示用，如 `ms`、`0.1%` |
| `maps_to` | string | 视 scope | `scope=config` **必填**，指向库宏名 |

**`scope` 语义是强制区分的核心**：

| scope | 落到哪里 | 改它的代价 |
|---|---|---|
| `config` | `generated/efw_user_config.h` 中的宏 | 重新编译全库 |
| `instance` | 生成代码里的初始化结构体 | 只重新编译应用 |

如果省略 `scope`，用户无法判断“改 kp 要不要全面重编”，所以 schema 层直接拒绝（`CATALOG_INVALID`）。

### 5.5 `emit`

| 字段 | 类型 | 说明 |
|---|---|---|
| `header` | string | 需要 include 的头文件（相对于 `efw/include`） |
| `base_header` | string | 基类头文件，供一致性检查递归校验 |
| `ops_type` | string | ops 结构体类型，如 `efw_sensor_ops_t` |
| `type_const` | string | 组件类型枚举，如 `EFW_SENSOR_LINE_TRACKING` |
| `ops_symbol` | string | 生成代码引用的 ops 符号模板，统一为 `{id}_ops` |
| `register` | string | 注册函数名 |
| `callbacks` | string[] | 该 kind 的回调槽位，决定 `impl.<slot>` 的合法键 |
| `data_type` | string | 可选；数据形态的 C 类型，覆盖 kind 级自然签名 |
| `unregister` | string | 可选，对称清理函数 |

`data_type` 只影响“用户函数怎么接收数据”：

- `sensor`：`read` 自然签名变为 `efw_status_t <fn>(<data_type> *out)`，适配层校验 `out_size >= sizeof(<data_type>)`
- `actuator`：`write` 自然签名变为 `efw_status_t <fn>(const <data_type> *cmd)`，适配层校验 `cmd_size >= sizeof(<data_type>)`

没有 `data_type` 时使用 kind 级默认（传感器按 `float*` 数组、执行器按 `int32_t` 标量）。

`emit` 是生成器的唯一定制点。实例 ops 的声明类型取自 `ops_type`，符号名按 `ops_symbol` 模板展开，注册调用取自 `register`，用户函数槽位取自 `callbacks`；生成器不需要理解组件语义，因此新增组件不需要改生成器代码——这是社区组件能够接入的前提。

### 5.6 `resources`

```json
"resources": [
  { "kind": "uart", "from": ["bus_id"] },
  { "kind": "pin", "from": ["port", "pin"] }
]
```

每条声明一项独占资源：`kind` 是资源品类，`from` 是实例参数里拼出资源键的字段（按顺序用 `:` 连接）。`hal.uart(bus_id=3)` 声明 `uart:3`，`hal.gpio(port=A, pin=12)` 声明 `pin:A:12`。

`efw check` 汇总全部实例的声明，同一资源被两个实例声明时给 `RESOURCE_CONFLICT`（阻断）。缺字段的实例跳过，交给参数校验报告。不同 `kind` 的同号资源互不影响：`uart:3` 与 `i2c:3` 可以共存。

当前 catalog 中 `hal.timer` 与 `hal.pwm` 共用 `timer` 品类，因此 TIM2 不能同时被当作通用定时器和 PWM；`hal.gpio` 用 `pin` 品类，同一引脚不能绑两个逻辑名。`hal.custom` 不声明资源。

### 5.7 `state_machine` 不是 catalog kind

`state_machine` 是**蓝图原语**，不是可注册组件；catalog 不接受该 kind，任何条目使用它都必须被前置拒绝，不能回退成按设备类生成。

- 状态机的语义与生成归 Studio：`state.state` / `state.branch` / transition 组成 state region，见 `docs/designs/blueprint-v2.md` §7.3、§4.4。
- 状态机没有 `emit.header` / `ops_type` / `register`：它不注册进运行时表，由所属 module tick 驱动，因此 `emit` 的必填字段对它没有意义。
- 生成器只有「算法」与「设备」两条分支，`state_machine` 条目落进去会按设备模板取 `emit` 字段并失败；因此改为在加载期拒绝：`Catalog.load` 遇到该 kind 即报 `KIND_REJECTED`（exit 1），指向 `/components/<i>/kind`。
- 早期草稿把该值列在 `kind` 枚举里；撤销不涉及 `schema` 版本，因为从未存在过合法条目。

## 6. 一致性测试

catalog 与库的一致性由 CI 门禁保证，**不属于用户工程的 `efw check`**。三条断言：

1. 每个 `emit.header` 对应的文件存在
2. 每个 `emit.ops_symbol` 在该头文件中被声明
3. 每个 `params[].maps_to` 在 `efw/include/efw/core/config.h` 中存在同名宏

这样库改名而 catalog 未跟随时测试立即失败，不需要解析 C 语义。

## 7. 演进规则

- `id` 一旦发布**不可修改**，社区工程会引用它
- `version` 语义化；破坏性变更递增主版本
- catalog 自身的 `schema` 独立于条目 `version`
- 第三方组件预留 `vendor.name` 命名空间，v1 不实现多来源合并与远程拉取

## 8. CLI 消费方式

```
efw catalog list [--kind sensor] [--json]
efw catalog show sensor.line_tracking [--json]
```

`efw add --type <id>` 时，从 catalog 取默认参数值填入新实例，用户只改需要改的项。

## 9. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-15 | 初稿：定义 schema 1，`scope` 强制，`resources` 仅记录 |
| 2026-11-15 | `resources` 启用：改为 `kind` + `from` 声明，`check` 据此给 `RESOURCE_CONFLICT` |
| 2026-11-15 | A1：`emit` 增加 `ops_type`、`type_const`、`ctx_type`、`ctx_buffer`、`callbacks`；`ops_symbol` 明确为 `{id}_ops` 模板，库不提供预置 ops 实例 |
| 2026-11-15 | A3：`emit.header` 使用库真实路径（`efw/hal/...`、`efw/device/...`、`efw/algorithm/...`），设备/算法条目补充 `emit.base_header` |
| 2026-11-15 | A5：一致性断言改为校验 `ops_type`/`ctx_type`/`type_const` 与 `maps_to`，并递归扫描 `base_header` |
| 2026-11-15 | 新增首个 comm 条目 `comm.uart`：main 绑定 `hal`，生成器写入 `ops.hal_name`，注册顺序 HAL → comm |
| 2026-11-15 | `emit` 增加 `data_type`：组件级覆盖自然签名的数据形态（line_tracking/imu/encoder/ultrasonic/motor） |
| 2026-11-15 | 生成器改为消费 `ops_type` / `ops_symbol` / `register` / `callbacks`，不再按 kind 硬编码 |
| 2026-11-15 | `state_machine` 不再作为 catalog kind（§5.7）：它是蓝图原语，catalog 不接受；逻辑能力归蓝图 IR（`blueprint-v2.md` §4.4） |
