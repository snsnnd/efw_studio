---
contract: studio-cli
status: draft
created_at: 2026-11-15
scope: efw-studio v1
depends_on: [studio-project-schema, studio-catalog-schema, studio-generation]
---

# CLI 契约（efw）

## 1. 定位

CLI 是用户操作工程的界面，同时是一个可编程接口。设计原则只有三条：

1. **单一数据模型**：所有命令读写同一个 `efw.project.json`，不引入第二份状态
2. **双呈现**：默认面向人，`--json` 面向程序；两者语义必须一致
3. **默认值面向人**：不加参数时给出可读结论，不报“缺少参数”

命令行是 **CLI 第一属性、可编程接口第二属性**。任何为程序便利而增加的能力，都不能降低人的可读性。

## 2. 两种运行模式

| 模式 | 命令 | 特征 |
|---|---|---|
| **声明式** | `gen` / `check` / `diff` | 只读工程，输出可复现；`gen` 是纯函数 |
| **命令式** | `add` / `rm` / `bind` / `set` / `patch` | 写工程 JSON，事务化 |

命令式操作**只写 `efw.project.json`**，从不直接改生成物。

### 命令式事务语义

每个写命令按固定顺序执行：

```
读取 → 结构校验 → 变更 → 引用/语义校验（增量）→ 原子写 → 输出变更摘要
```

要求：

| 属性 | 说明 |
|---|---|
| 原子性 | 临时文件 + rename；失败时磁盘零变化 |
| 幂等 | 重复执行结果一致；`add` 已存在默认报错，`--if-not-exists` 转为 no-op |
| 可预览 | `--dry-run` 输出将写入的 JSON Patch，不落盘 |
| 有反馈 | 成功时打印一行变更摘要，不静默成功 |
| 全量校验 | `--strict` 时把增量校验升级为全量 |

## 3. 命令表

### 3.1 工程

```
efw new --name <n> --target <mcu> [--core <c>] [--flash <kb>] [--ram <kb>]
        [--app <path>] [--in-place]
efw ls                            # 列出组件实例
efw show --id <name>              # 显示单个实例的完整配置
```

`--in-place` 用于在既有工程目录建立工程模型：只写 `efw.project.json`，不创建任何用户源码。`--app` 指定已有的 `main.c`，缺省 `Core/Src/main.c`。

### 3.2 编辑

```
efw add --type <catalog-id> --id <name> [--if-not-exists]
efw rm --id <name>
efw bind --id <name> --main <hal:x> [--extra <hal:y>[,<hal:z>]]
efw set --id <name> --param k=v [--param k2=v2]
efw set --module <key>=<0|1>
efw set --capacity <key>=<n>
efw patch --file <ops.json> [--dry-run]
```

### 3.3 生成与构建

```
efw check                 # 全量校验
efw gen                   # 生成到 generated/
efw gen --check           # 只判断生成物是否与工程同步
efw gen --dry-run         # 打印将写入的文件清单，不落盘
efw diff                  # 工程声明与生成物差异
efw build                 # 宿主 GCC 验证性构建
efw build --verbose       # 回放完整编译日志
efw doctor                # 环境检查
```

### 3.4 目录与自描述

```
efw catalog list [--kind <k>]
efw catalog show <id>
efw schema                # 自描述：全部命令、参数、返回结构
```

`doctor` 与 `schema` 同时服务人和 agent：前者定位环境问题，后者让程序无需硬编码命令表。

## 4. 输出契约

### 4.1 无 `--json`（默认，面向人）

成功：

```
✓ 已添加 sensor.line_tracking，id=line1
  主 IO 未绑定，下一步：efw bind --id line1 --main hal:adc1
```

失败：

```
✗ 循迹传感器需要 HAL，但工程里关掉了

  模块依赖：sensor.line_tracking → hal
  修复：efw set --module hal=1
  代码：MODULE_DISABLED
```

第一行是人类可读的结论，后面是细节。程序读 `--json`。

### 4.2 `--json`

成功：

```json
{ "ok": true, "data": { "id": "line1", "type": "sensor.line_tracking" } }
```

失败：

```json
{
  "ok": false,
  "errors": [
    {
      "code": "MODULE_DISABLED",
      "path": "/components/0/type",
      "message": "sensor.line_tracking 需要 HAL，当前 hal=false",
      "hint": "efw set --module hal=1"
    }
  ],
  "warnings": [
    {
      "code": "PARAM_IS_DEFAULT",
      "path": "/components/1/params/kp",
      "message": "kp 等于默认值，可能忘了配置"
    }
  ]
}
```

约束：

| 项 | 规则 |
|---|---|
| `--json` | **始终显式**；stdout 非 TTY 时不自动切换 |
| stdout | 只输出结果数据，无进度、无颜色 |
| stderr | 进度、警告横幅、构建日志 |
| `path` | JSON Pointer，指向 `efw.project.json` 内的具体位置 |
| 排序 | `errors` / `warnings` 按 `path` 字典序，保证输出稳定可 diff |
| 退出码 | 与 `ok` 一致 |

### 4.3 构建输出

```json
{
  "ok": false,
  "summary": { "errors": 2, "warnings": 1 },
  "diagnostics": [
    { "file": "generated/efw_generated.c", "line": 42, "column": 5,
      "severity": "error", "code": "-Wunused-variable",
      "message": "'efw_line1_ops' defined but not used" },
    { "severity": "error", "code": "LINK",
      "message": "undefined reference to `efw_sensor_register'" }
  ],
  "log": "build/build.log"
}
```

无位置信息的诊断省略 `file`/`line`/`column`，靠 `code` 分类。

## 5. 退出码

| 码 | 含义 | 典型场景 |
|---|---|---|
| 0 | 成功 | |
| 1 | 业务失败 | 校验不通过、构建失败、生成物不同步 |
| 2 | 用法错误 | 未知命令、缺必填参数、参数格式错 |
| 3 | 环境错误 | 缺 cmake、找不到 EFW 库、schema 版本不支持 |
| 4 | 内部错误 | 未预期异常 |

## 6. 错误码表

| 码 | 层 | 阻断 | 含义 |
|---|---|---|---|
| `SCHEMA_INVALID` | 结构 | 是 | JSON 不合法或缺必填字段 |
| `SCHEMA_VERSION` | 结构 | 是 | schema 版本不支持 |
| `BAD_ID` | 结构 | 是 | id 不符合 `[a-z][a-z0-9_]*` |
| `DUPLICATE_ID` | 结构 | 是 | id 重复 |
| `UNKNOWN_COMPONENT` | 引用 | 是 | 组件类型不在 catalog |
| `UNKNOWN_IO` | 引用 | 是 | 绑定的句柄不存在 |
| `IO_REQUIRED` | 引用 | 是 | 设备类缺少主 IO |
| `TOO_MANY_EXTRA` | 引用 | 是 | extra 数量超 catalog 或宏上限 |
| `UNKNOWN_PARAM` | 语义 | 是 | 参数未在 catalog 声明 |
| `SCOPE_MISMATCH` | 语义 | 是 | config 参数写进了实例参数 |
| `PARAM_TYPE` | 语义 | 是 | 参数类型不符 |
| `PARAM_RANGE` | 语义 | 是 | 参数越界 |
| `MODULE_DISABLED` | 语义 | 是 | 组件依赖的模块被关闭 |
| `CAPACITY_EXCEEDED` | 语义 | 是 | 实例数超过容量 |
| `TARGET_UNSUPPORTED` | 语义 | 是 | 目标核低于 ARMv7-M |
| `SOURCE_MISSING` | 语义 | 是 | `sources.app` 或 `impl.file` 不存在 |
| `GENERATED_MODIFIED` | 生成 | 是 | 生成物被手改 |
| `USER_REGION_BROKEN` | 生成 | 是 | USER CODE 区标记不完整 |
| `BUILD_FAILED` | 构建 | 是 | 编译或链接失败 |
| `TOOLING` | 环境 | 是 | 缺少 cmake / 编译器 |
| `LIB_NOT_FOUND` | 环境 | 是 | `efw.path` 无效 |
| `PARAM_IS_DEFAULT` | 提示 | 否 | 参数等于默认值 |
| `UNUSED_COMPONENT` | 提示 | 否 | 组件已定义但未被引用 |
| `GENERATED_EXTRA_FILE` | 提示 | 否 | 生成目录里存在非生成文件 |

`path` 一律使用 JSON Pointer；对 `TARGET_UNSUPPORTED` 这类无具体位置的错误，`path` 省略。

## 7. `patch` 操作格式

```json
[
  { "op": "add",  "component": { "id": "line1", "type": "sensor.line_tracking" } },
  { "op": "bind", "id": "line1", "io": { "main": "hal:adc1" } },
  { "op": "set",  "id": "line1", "params": { "channels": 8 } },
  { "op": "rm",   "id": "line2" }
]
```

规则：

- 四个操作按数组顺序原子应用，任一失败则整批回滚
- 不提供嵌套路径写入，避免变成通用 JSON 补丁
- `patch` 属于自动化命令，不出现在默认 `help` 的常用列表中

## 8. 明确不做

| 不做 | 理由 |
|---|---|
| 交互式向导 | 用户需要可重复的命令，而不是问答 |
| TTY 检测自动切换 JSON | 隐式行为导致难以预测 |
| 自动执行 `hint` 中的修复命令 | 由用户或 agent 决定是否执行 |
| 通用 JSON 补丁 | `patch` 只做四种结构化操作 |

## 9. 暂缓接入（v1 之后）

以下能力**不是永久不做**，而是等核心闭环稳定后再接入，避免生成链路尚未定型时被外部工程格式牵制。

| 能力 | 前置条件 |
|---|---|
| 解析 `.ioc` 生成初始工程 | `new/in-place → gen → build` 闭环稳定；catalog 覆盖常用外设 |
| 读写 Keil `.uvprojx` | 同上；需确认目标 Keil 工程格式版本 |
| 交叉编译 `arm-none-eabi` | 尺寸报告与 toolchain 探测可用 |

## 10. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-15 | 初稿：命令表、输出契约、错误码表 |
| 2026-11-15 | `.ioc` / Keil 接入改为暂缓，补充前置条件 |
