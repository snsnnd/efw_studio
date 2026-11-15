---
contract: studio-project-schema
status: draft
created_at: 2026-11-15
scope: efw-studio v1
depends_on: []
---

# 工程模型契约（efw.project.json）

## 1. 定位

`efw.project.json` 是**唯一事实源**。生成物、构建结果、Keil 工程都从它派生，不能反向成为事实源。

两条使用路径共用它：

| 路径 | 入口 | 特征 |
|---|---|---|
| 声明式 | 手写 JSON、`efw gen`、`efw check` | `gen` 是纯函数，同输入同输出 |
| 命令式 | `efw add/bind/set/rm/patch` | 事务化改写 JSON，不碰生成物 |

用户可以直接手写这个文件，CLI 只是可选的编辑器。

## 2. 顶层结构

```json
{
  "schema": 1,
  "generator": "efw-studio 0.3.0",
  "efw": { "path": "../efw", "version": "0.12.0" },
  "target": {
    "mcu": "stm32f103c8",
    "core": "cortex-m3",
    "toolchain": "gcc",
    "flash_kb": 64,
    "ram_kb": 20
  },
  "modules": {
    "comm": false,
    "actuator": false,
    "state_machine": false,
    "algo_attitude_complementary": false
  },
  "capacity": { "sensors": 8, "actuators": 4, "algos": 8 },
  "components": [
    {
      "id": "line1",
      "type": "sensor.line_tracking",
      "io": { "main": "hal:adc1", "extra": [] },
      "params": { "channels": 8 },
      "impl": { "file": "Core/Src/line1_impl.c" }
    },
    {
      "id": "pid_l",
      "type": "algo.pid",
      "params": { "kp": 1.2, "ki": 0.05, "kd": 0.0 }
    }
  ],
  "sources": {
    "app": "Core/Src/main.c",
    "generated_dir": "generated"
  }
}
```

## 3. 字段规范

### 3.1 顶层

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `schema` | int | 是 | 本契约版本，当前为 `1` |
| `generator` | string | 否 | 最后写入的生成器版本，仅记录用途 |
| `efw` | object | 是 | 库定位 |
| `target` | object | 是 | 目标芯片与容量 |
| `modules` | object | 否 | 模块开关，缺省表示全用库默认值 |
| `capacity` | object | 否 | 容量上限，缺省表示全用库默认值 |
| `components` | array | 否 | 组件实例，缺省为空 |
| `in_place` | bool | 否 | 工程由 `efw new --in-place` 建立时为 `true`；此时 `gen` 不创建 `sources.app` |
| `sources` | object | 是 | 用户源码位置 |

### 3.2 `efw`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `path` | string | 是 | EFW 库根目录，相对工程文件所在目录或绝对路径 |
| `version` | string | 否 | 期望的库版本，缺失时不校验 |

### 3.3 `target`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `mcu` | string | 是 | 芯片型号，自由字符串，v1 不做芯片数据库校验 |
| `core` | string | 是 | `cortex-m3` / `cortex-m4` / `cortex-m7`；v1 拒绝 `cortex-m0` |
| `toolchain` | string | 否 | `gcc`（宿主验证构建，默认）或 `arm-none-eabi`（裸机目标构建）；缺省按 `gcc` 处理 |
| `flash_kb` | int | 是 | 用于尺寸报告算占用率 |
| `ram_kb` | int | 是 | 用于尺寸报告算占用率 |

`core` 低于 ARMv7-M 时直接报 `TARGET_UNSUPPORTED`，与库内 `config.h` 的 `#error` 保持一致。

### 3.4 `modules` 与 `capacity`

键名与库内宏一一对应，小写去前缀：

| JSON 键 | 库宏 |
|---|---|
| `hal` | `EFW_ENABLE_HAL` |
| `comm` | `EFW_ENABLE_COMM` |
| `module` | `EFW_ENABLE_MODULE` |
| `sensor` | `EFW_ENABLE_SENSOR` |
| `actuator` | `EFW_ENABLE_ACTUATOR` |
| `algorithm` | `EFW_ENABLE_ALGORITHM` |
| `state_machine` | `EFW_ENABLE_STATE_MACHINE` |
| `event` | `EFW_ENABLE_EVENT` |
| `scheduler` | `EFW_ENABLE_SCHEDULER` |
| `command` | `EFW_ENABLE_COMMAND` |
| `async_io` | `EFW_ENABLE_ASYNC_IO` |
| `hal_stm32` | `EFW_ENABLE_HAL_STM32` |
| `algo_pid` / `algo_moving_avg` / `algo_low_pass` / `algo_ramp` / `algo_encoder_speed` / `algo_attitude_complementary` | 对应的 `EFW_ENABLE_ALGO_*` |

| JSON 键 | 库宏 |
|---|---|
| `sensors` | `EFW_MAX_SENSORS` |
| `actuators` | `EFW_MAX_ACTUATORS` |
| `algos` | `EFW_MAX_ALGOS` |
| `hals` / `comms` / `modules` / `state_machines` / `scheduler_tasks` | 对应 `EFW_MAX_*` |
| `extra_io` | `EFW_MAX_DEVICE_EXTRA_IO` |

**只写与默认值不同的项**。生成 `efw_user_config.h` 时同样只写差异项，避免库升级新增开关后老工程行为漂移。

两个对象的取值类型在结构校验阶段检查：`modules` 的值必须是布尔值，`capacity` 的值必须是非负整数；不符报 `SCHEMA_INVALID`，不进入语义校验。

### 3.5 `components[]`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | string | 是 | 工程内唯一，合法 C 标识符，`[a-z][a-z0-9_]*` |
| `type` | string | 是 | catalog 中的组件 id |
| `io` | object | 视组件 | 设备类必填，算法类省略 |
| `params` | object | 否 | 键必须在 catalog 中声明且 `scope=instance` |
| `impl` | object | 否 | 用户实现绑定，缺省按命名约定推导 |

`io`：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `main` | string | 设备类必填 | 形如 `hal:adc1` / `comm:uart2` |
| `extra` | string[] | 否 | 顺序有语义，长度 ≤ catalog 声明数且 ≤ `EFW_MAX_DEVICE_EXTRA_IO` |

`impl`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `file` | string | 用户实现文件，相对工程根目录 |
| `<slot>` | string | 覆盖该回调的默认函数名；`slot` 必须属于该组件的 `emit.callbacks` |

各 kind 的合法槽位：

| kind | 必需槽位 | 可选槽位（弱符号默认实现） |
|---|---|---|
| `hal` | `read`、`write` | `init`、`ioctl` |
| `comm` | `send`、`recv` | `open`、`close` |
| `sensor` | `read` | `init` |
| `actuator` | `write` | `init`、`enable`、`disable` |

**默认命名约定**：`<id>_<slot>`，例如 `line1_read`、`uart1_send`。约定覆盖绝大多数场景，`impl` 只用于例外；函数名必须合法、全工程唯一，且不能以 `efw_` / `g_efw_` 开头。

`ctx` 不属于用户命名项：生成器为每个设备实例提供弱符号 `void *<id>_ctx`，用户需要私有状态时在实现文件里定义同名强符号即可覆盖。

### 3.6 `sources`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `app` | string | 否 | 用户 `main.c` 路径，缺省 `Core/Src/main.c` |
| `generated_dir` | string | 是 | 生成目录，默认 `generated` |
| `include_dirs` | string[] | 否 | 额外 include 路径 |
| `platform_init` | string | 否 | 生命周期入口调用的平台初始化函数，缺省 `efw_platform_host_init` |
| `platform_header` | string | 否 | 平台初始化函数所在头文件，缺省 `efw/platform/host.h` |

`platform_init` / `platform_header` 只影响宿主/Keil 生成；`target.toolchain=arm-none-eabi` 时固定使用裸机平台 `efw_platform_bare_init()`，忽略这两个字段。

路径规则：

- `app` / `generated_dir` / `impl.file` 必须是**工程内相对路径**：不得为绝对路径、不得带盘符、不得包含 `..`
- `app` 与所有组件的 `impl.file`（含缺省 `Core/Src/<id>_impl.c`）必须互不相同
- 违反时分别报 `PATH_INVALID` / `PATH_DUPLICATE`，`gen` 在落盘前拒绝执行

## 4. 不变量

生成前必须全部成立，任一违反即 `check` 失败：

1. `schema` 等于当前支持的版本
2. `components[].id` 唯一且符合 `[a-z][a-z0-9_]*`
3. `components[].type` 存在于 catalog
4. 设备类组件有 `io.main`；`io.extra` 长度不超过 catalog 声明数
5. `params` 的键在 catalog 中声明，且 `scope=instance`
6. `params` 值类型与范围符合 catalog 声明
7. 组件 `requires.modules` 中的模块不被关闭
8. 同类型实例数不超过 `capacity` 对应上限
9. `sources.app` 存在（缺失只提示，`gen` 会生成骨架）
10. `sources.app` / `generated_dir` / `impl.file` 均为工程内相对路径
11. `sources.app` 与各 `impl.file` 互不重复

`scope=config` 的参数**不允许**出现在 `components[].params`，应写进 `modules` / `capacity`。

## 5. 版本与迁移

- `schema` 是整数，不兼容变更时递增
- 读取时遇到更高版本 → `SCHEMA_VERSION`，拒绝处理
- 读取时遇到未知字段 → **保留并在写回时原样输出**（前向兼容）
- `schema=1` 无历史版本需要迁移

## 6. 与 C 代码的边界

| 内容 | 位置 |
|---|---|
| 选哪些组件、绑哪个 IO、参数值、模块开关 | `efw.project.json` |
| 业务逻辑（`read` / `poll` 函数体） | 用户 C 文件 |
| 生成代码引用用户函数的唯一方式 | `impl` 或命名约定 |

JSON **不描述函数体**。一旦允许内联 C 代码片段，就会滑向“用 JSON 写 C”，生成器也会失去可校验性。

## 7. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-15 | 初稿：定义 schema 1 |
| 2026-11-15 | `impl` 细化为 `impl.<slot>` 函数名映射；`ctx` 改由生成器弱符号提供 |
| 2026-11-15 | 路径限制在工程内；`app` 与 `impl.file` 不得重复 |
| 2026-11-15 | `target.toolchain` 扩展为 `gcc` / `arm-none-eabi`，未知值报 `TARGET_UNSUPPORTED` |
| 2026-11-15 | `sources` 新增 `platform_init` / `platform_header`，供 Keil 与板级工程替换宿主平台入口 |
| 2026-11-15 | 新增 `in_place` 标记；`modules` / `capacity` 的取值类型纳入结构校验 |
