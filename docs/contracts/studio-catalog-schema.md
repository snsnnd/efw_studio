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

## 2. 位置

`efw/catalog/components.json`，随库一起演进。

放库内的理由：

1. 库新增算法或修改宏时，catalog 必须同步，同仓库才能做一致性测试
2. 它是纯数据，不参与编译，不引入构建期依赖
3. studio 只读取，不生成、不修改

## 3. 顶层结构

```json
{
  "schema": 1,
  "efw_version": "0.12.0",
  "components": [ /* 条目数组 */ ]
}
```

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
| `kind` | string | 是 | `hal` / `comm` / `sensor` / `actuator` / `algorithm` / `module` / `state_machine` |
| `title` | string | 是 | 面向人的名称 |
| `version` | string | 是 | 语义化版本 |
| `requires` | object | 是 | 依赖的模块与组件 |
| `io` | object/null | 是 | 设备类必填，算法/状态机为 `null` |
| `params` | array | 是 | 可为空数组 |
| `emit` | object | 是 | 生成器锚点 |
| `resources` | array | 否 | 需要独占的资源，v1 只记录不校验 |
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
| `ops_symbol` | string | 生成代码引用的 ops 符号 |
| `register` | string | 注册函数名 |
| `unregister` | string | 可选，对称清理函数 |

`emit` 是生成器的唯一定制点。生成器不需要理解组件语义，只按这三个字段拼接，因此新增组件不需要改生成器代码——这是社区组件能够接入的前提。

### 5.6 `resources`

```json
"resources": [ { "type": "timer", "role": "pwm" } ]
```

v1 只写入 catalog、不参与校验。字段现在保留，后续开启互斥检查时不必改格式。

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
