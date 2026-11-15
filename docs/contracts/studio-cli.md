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
| **命令式** | `import` / `add` / `rm` / `bind` / `set` / `patch` | 写工程 JSON，事务化 |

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
efw import [<dir|.ioc|.uvprojx>] [--name <n>] [--mcu <m>] [--core <c>]
           [--flash <kb>] [--ram <kb>] [--app <path>]
efw import --sync                 # 按现有 .ioc 刷新引脚与外设，不重建工程
efw ls                            # 列出组件实例
efw show --id <name>              # 显示单个实例的完整配置
```

`--in-place` 用于在既有工程目录建立工程模型：只写 `efw.project.json`（含 `in_place: true`），不创建任何用户源码，后续 `gen` 也不会补建 `Core/Src/main.c`。`--app` 指定已有的 `main.c`，缺省 `Core/Src/main.c`。

`import` 用于已有 CubeMX / Keil 工程：读取 `.ioc` 的 `Mcu.Name`、`ProjectManager.ProjectName`，或 Keil 的 `Device`/`TargetName`，原地写 `efw.project.json`，**不复制、不改写** `.ioc` / `.uvprojx` / `Core/`。内核与容量按型号查内置表；未收录型号用 `--mcu` / `--core` / `--flash` / `--ram` 补齐。`sources.platform_init` 从 `Core/Src` 扫描 `efw_platform_*` 定义，找不到时回退 `efw_platform_host_init` 并给警告。

`.ioc` 中已启用的外设（跳过 `NVIC`/`RCC`/`SYS`/`DBGMCU`）与已配置引脚（`<pin>.Signal`、`<pin>.GPIO_Label`）会解析为**只读清单**：JSON 里是 `data.hardware.peripherals` / `data.hardware.pins`，文本模式打印外设列表和引脚数。

清单中的外设同时按类别映射为 HAL 组件实例，写入 `components`：

| 外设 | 组件 | id / bus_id |
|---|---|---|
| `USARTx` / `UARTx` / `LPUARTx` | `hal.uart` | `uart<n>` / `n` |
| `I2Cx` | `hal.i2c` | `i2c<n>` / `n` |
| `SPIx` | `hal.spi` | `spi<n>` / `n` |
| `ADCx` | `hal.adc` | `adc<n>` / `n` |
| `TIMx`（有 `Channel-PWM*` 键） | `hal.pwm` | `pwm<n>` / `n` |
| `TIMx`（其它用途，如编码器接口） | `hal.timer` | `tim<n>` / `n` |
| 带 `GPIO_Label` 的 GPIO 引脚 | `hal.gpio` | `<label>` / `params.port+pin` |

每个实例只设 `params.bus_id`（GPIO 为 `port` / `pin`），不写 `impl`，由 `gen` 生成 `<id>_impl.c` 骨架。GPIO 组件只承担“逻辑名 → 物理引脚”这一层绑定：方向、上下拉、速度、初始电平都是 CubeMX 的权威数据，由 `MX_GPIO_Init` 配置，不复制进 `efw.project.json`。映射后即可 `efw gen`。

映射出的 HAL 实例超过库默认 `EFW_MAX_HALS` 时，`import` 会把 `capacity.hals` 提升到 8 的整数倍并打印提示，保证 `check` 直接通过。

**不映射**的情况会以 `HARDWARE_UNMAPPED` 提示：catalog 暂无对应类型的外设（`DAC`/`CAN`/`USB`/`ETH`/看门狗），以及没有 `GPIO_Label` 的 GPIO 引脚。引脚清单本身仍完整保存在 `hardware.pins`。

工程与 EFW 库不在同一盘符时无法相对化，`efw.path` 写绝对路径（读取端两种写法都支持）。

**引脚同步**：`.ioc` 是引脚的权威来源，`efw.project.json` 里保存的是快照。改完 CubeMX 后运行 `efw import --sync`，它只更新已有 `hal.gpio` 组件的 `port`/`pin`、补齐 `.ioc` 里新增的带标签引脚与外设，**不删除**工程里找不到对应标签的组件（只提示），也不改动其它组件的参数；无变更时不写盘。`efw check` 会比对快照与 `.ioc`，不一致给 `HARDWARE_DRIFT` 提示（不阻断），提示运行 `--sync`；工程内没有 `.ioc` 时不做比对。`gen` 仍然只读 `efw.project.json`，保持纯函数。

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

`add` 成功后若新实例与既有组件争用资源（例如两个 `hal.uart` 都用默认 `bus_id=0`），会把 `RESOURCE_CONFLICT` 打到 stderr，并写入 `--json` 的 `warnings`；添加本身仍成功，阻断留给 `check`。

### 3.3 生成与构建

```
efw check                 # 全量校验
efw gen                   # 生成到 generated/
efw gen --check           # 只判断生成物是否与工程同步
efw gen --dry-run         # 打印将写入的文件清单，不落盘
efw diff                  # 工程声明与生成物差异
efw build                 # 按 target.toolchain 构建（gcc=宿主验证，arm-none-eabi=裸机目标）
efw build --verbose       # 回放完整编译日志
efw build --no-gen        # 跳过构建前的自动生成，要求生成物已同步
efw keil                  # 输出 Keil 集成清单（源文件 / include / 宏 / 选项）
efw keil --uvprojx <path>          # 预览将并入 .uvprojx 的增量，不写盘
efw keil --uvprojx <path> --write  # 把缺失项并入 .uvprojx（幂等，不改其它节点）
efw keil --write                   # 自动定位工程内唯一 .uvprojx 并写入
efw keil --write --build           # 写入后调用 UV4 批量构建并解析日志
efw keil --build --uv4 <path>      # 指定 UV4.exe；缺省读 EFW_UV4 / PATH
efw doctor                # 环境检查（含可选的 arm-none-eabi 工具链）
```

`gen` 在渲染前执行与 `check` 相同的校验；校验有错误时直接退出 1，不写入任何文件。
`build` 默认先执行一次 `gen`，因此"校验 → 生成 → 构建"可以一条命令完成；`--no-gen` 用于要求生成物已由 CI 预先生成的场景。
`keil` 的清单不含宿主平台 `efw/src/platform/host.c`；写入模式只在 `EFW` 分组内追加缺失的源文件，并向 `IncludePath` / `Define` / AC6 的 `MiscControls` 追加缺失项，不改动其它分组、目标选项与文件节点；重复执行为 no-op。写入模式会检查 `platform_init` 是否已在工程包含的 `.c` 文件中定义，未找到时只提示不阻断。`--build` 在写入后调用 UV4 批量构建并解析日志；找不到 UV4 时返回 3（`KEIL_UNSUPPORTED`），构建有错误时返回 1（`BUILD_FAILED`）。

`keil` 不新建 `.uvprojx`：CubeMX 每次生成代码都会同时产出 Keil 工程，EFW 再建一份会与它争夺同一份权威数据（器件包、启动文件、链接配置），且每支持一个系列都要维护一套厂商数据表。工程文件缺失时应重新用 CubeMX 生成，或从版本控制恢复，再用 `--write` 并入。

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
| `KIND_REJECTED` | 引用 | 是 | catalog 条目用了不可注册的 kind（如 `state_machine`：蓝图原语，见 `studio-catalog-schema.md` §5.7） |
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
| `SOURCE_MISSING` | 语义 | 否 | `sources.app` 或 `impl.file` 尚未创建；`gen` 会生成骨架 |
| `IMPL_NAME_INVALID` | 语义 | 是 | `impl.<slot>` 槽位不存在，或函数名不是合法 C 标识符 / 用了保留前缀 |
| `IMPL_NAME_DUPLICATE` | 语义 | 是 | 两个回调映射到同一个函数名 |
| `PATH_INVALID` | 语义 | 是 | `sources.app` / `sources.generated_dir` / `impl.file` 不是工程内相对路径 |
| `PATH_DUPLICATE` | 语义 | 是 | `sources.app` 或两个组件的 `impl.file` 指向同一个文件 |
| `RESOURCE_CONFLICT` | 语义 | 是 | 两个实例声明了同一个物理资源（同 `bus_id` 的 UART/TIM/ADC 等，或同一引脚） |
| `GENERATED_MODIFIED` | 生成 | 是 | 生成物缺失、被手改，或工程已变更但未重新生成 |
| `USER_REGION_BROKEN` | 生成 | 是 | USER CODE 区标记不完整 |
| `BUILD_FAILED` | 构建 | 是 | 编译或链接失败 |
| `KEIL_PROJECT_MISSING` | Keil | 是 | 找不到 `.uvprojx`，或自动发现时存在多个 |
| `KEIL_PROJECT_INVALID` | Keil | 是 | 工程文件不是合法 XML，或缺少 `Project` / `Targets` |
| `KEIL_TARGET_MISSING` | Keil | 是 | `--target` 指定的目标不存在 |
| `KEIL_UNSUPPORTED` | Keil | 是 | 缺少 `Groups` 或 `Cads/VariousControls`，不是受支持的 MDK 工程 |
| `TOOLING` | 环境 | 是 | 缺少 cmake / 编译器 |
| `LIB_NOT_FOUND` | 环境 | 是 | `efw.path` 无效 |
| `PARAM_IS_DEFAULT` | 提示 | 否 | 参数等于默认值 |
| `HARDWARE_DRIFT` | 提示 | 否 | 引脚快照与 `.ioc` 不一致，或 `.ioc` 里的带标签引脚未在工程声明 |
| `UNUSED_COMPONENT` | 提示 | 否 | 组件已定义但未被引用 |
| `GENERATED_EXTRA_FILE` | 提示 | 否 | 生成目录里存在非生成文件 |
| `HARDWARE_UNMAPPED` | 提示 | 否 | `import` 时外设或引脚未能映射为组件 |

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
| `.ioc` 复用模式（AF）映射为组件 | 引脚功能由 CubeMX 的 `MX_*_Init` / `HAL_*_MspInit` 配置，组件只通过 `bus_id` 引用外设句柄；再建 AF 引脚组件会形成第二份权威数据 |
| `.ioc` 时钟树解析与复制 | `SystemClock_Config()` 是唯一真相；EFW 只需要 `flash_kb` / `ram_kb` 写链接脚本，不依赖频率 |
| Keil `.uvprojx` 从零生成 | CubeMX 生成代码时必然同时产出 Keil 工程，EFW 再建一份会成为第二份权威数据；工程文件缺失应重新用 CubeMX 生成或从版本控制恢复 |

## 9. 暂缓接入（v1 之后）

以下能力**不是永久不做**，而是等核心闭环稳定后再接入，避免生成链路尚未定型时被外部工程格式牵制。原表三项里，`.ioc` 引脚映射与 `arm-none-eabi` 已完整落地、Keil 只落地了增量写入；AF 映射、时钟树解析与 Keil 从零生成已确认不属于 EFW 职责，移入 §8「明确不做」。因此本节拆成「仍暂缓」与「已转正」两段，避免把已完成的能力读成未做。

### 9.1 仍暂缓

| 能力 | 前置条件 |
|---|---|
| 完整改写现有 Keil 工程的分散加载与调试配置 | 链接脚本、调试器与烧写配置由 Keil 维护，EFW 只保证源文件、include 与宏正确 |
| LiteTune 运行期调参 | 宿主侧帧与握手助手可用，但端到端未验证，不接 CLI |

### 9.2 已从暂缓转正（v1 内完成）

| 能力 | 落点 |
|---|---|
| `.ioc` 引脚清单映射为组件实例 | T16 / T17：带 `GPIO_Label` 的引脚映射为 `hal.gpio`（只记录 `port`/`pin`），`import --sync` 拉平快照，`check` 给 `HARDWARE_DRIFT` |
| Keil `.uvprojx` 增量写入 | T14 / T15：`keil --write` 并入 EFW 分组、`IncludePath`、`Define`、AC6 选项；`--build` 调 UV4 并解析日志 |
| 交叉编译 `arm-none-eabi` | T13：`target.toolchain=arm-none-eabi`，产出 elf/bin/hex/map 与尺寸报告 |
| 资源互斥校验 | T18：catalog 的 `resources` 声明 `kind` 与取参字段，`check` 对同 `bus_id` / 同引脚给 `RESOURCE_CONFLICT` |

## 10. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-15 | 初稿：命令表、输出契约、错误码表 |
| 2026-11-15 | `.ioc` / Keil 接入改为暂缓，补充前置条件 |
| 2026-11-15 | `SOURCE_MISSING` 降为提示（gen 会自愈）；`gen` 前置校验失败不落盘；`build` 默认先 `gen`，新增 `--no-gen` |
| 2026-11-15 | 新增 `IMPL_NAME_INVALID` / `IMPL_NAME_DUPLICATE`：校验 `impl.<slot>` 映射 |
| 2026-11-15 | 新增 `PATH_INVALID` / `PATH_DUPLICATE`：工程路径不得越界，`app` 与 `impl.file` 不得重复 |
| 2026-11-15 | `new --app` 越界路径在写盘前拒绝（`PATH_INVALID`，退出码 2）；`CMakeLists.txt` 使用组件实际 `impl.file` |
| 2026-11-15 | `add` 成功后对新增实例的资源争用给 `RESOURCE_CONFLICT` 提示（不阻断） |
| 2026-11-15 | `target.toolchain=arm-none-eabi` 时生成裸机 startup/linker/platform 文件，`build` 产出 `efw_app.elf/.bin/.hex` 并报告尺寸 |
| 2026-11-15 | 新增 `keil` 命令：输出手工集成清单，不修改 `.uvprojx` |
| 2026-11-15 | 新增 `import`：从 `.ioc` / `.uvprojx` 原地生成 `efw.project.json`，不解析引脚与外设 |
| 2026-11-15 | `import` 追加只读硬件清单（`hardware.peripherals` / `hardware.pins`），不生成组件 |
| 2026-11-15 | `import` 把外设映射为 HAL 组件实例（`bus_id` 取外设序号），`TIMx` 按 `Channel-PWM*` 区分 pwm/timer；未映射项给 `HARDWARE_UNMAPPED` |
| 2026-11-15 | 跨盘符工程（与 EFW 库不同盘）统一退回绝对路径，`import` / `gen` / `keil` 不再崩溃 |
| 2026-11-15 | `import` 把带 `GPIO_Label` 的引脚映射为 `hal.gpio`（只记 `port` / `pin`），超出默认容量时自动提升 `capacity.hals`；方向与上下拉仍由 CubeMX 维护 |
| 2026-11-15 | 新增 `import --sync` 与 `HARDWARE_DRIFT`：`.ioc` 为引脚权威来源，`check` 检测快照漂移，`gen` 仍保持纯函数 |
| 2026-11-15 | `keil --uvprojx/--write` 把缺失项并入已有工程（幂等）；新增 `KEIL_*` 错误码 |
| 2026-11-15 | `keil` 追加 AC6 警告开关、`platform_init` 定义检查与 `--build/--uv4` 构建验证 |
| 2026-11-15 | §9 拆为「仍暂缓」（从零建 `.uvprojx`、资源互斥、LiteTune）与「已转正」（`.ioc` 引脚映射、`.uvprojx` 增量写入、`arm-none-eabi`），与实际能力对齐 |
| 2026-11-15 | AF 映射与时钟树解析从「暂缓」移入 §8「明确不做」：属于 CubeMX 职责边界，复制会形成第二份权威数据 |
| 2026-11-15 | 新增 `keil --create`（从零生成 `.uvprojx`，仅 STM32F1）与 `KEIL_PROJECT_EXISTS`；新增 `RESOURCE_CONFLICT` 与 catalog `resources` 声明 |
| 2026-11-15 | 移除 `keil --create` / `--force` 与 `KEIL_PROJECT_EXISTS`：CubeMX 必然生成 `.uvprojx`，从零生成属重复能力，且需为每个系列维护厂商数据表；理由记入 §8 |
| 2026-11-15 | 结构错误里的 `SCHEMA_VERSION` 统一按环境错误返回 exit 3；`patch` 彻底不出现在 `--help`；`keil --write` 原子写并强制 UTF-8 声明 |
| 2026-11-15 | `gen --check` / `diff` 的缺失生成物按 `sources.generated_dir` 报路径并区分“生成物缺失”；`new` 早拒 `cortex-m0` |
| 2026-11-15 | 新增 `KIND_REJECTED`：catalog 加载即拒绝 `state_machine` kind（exit 1），杜绝按设备类误生成 |
