---
spec: efw-studio-cli-v1
status: accepted
created_at: 2026-11-15
scope: efw-studio v1
depends_on:
  - docs/contracts/studio-project-schema.md
  - docs/contracts/studio-catalog-schema.md
  - docs/contracts/studio-cli.md
  - docs/contracts/studio-generation.md
---

# EFW Studio CLI v1 实现规格

## 1. 目标与边界

按已评审的四份契约实现 `efw` 命令行工具，顺序为：

```
catalog → CLI 骨架 → gen → check → build → 黄金样例端到端
```

范围外：工作区里既有、但不属于本规格的两条工作线——Windows 运行环境修复（`desktop/`、`tools/`、`tests/*.mjs`、`efw_studio/service.py`，内容是优先用 `.venv-win` 解释器并隐藏控制台窗口），以及 `mishiduobao_f103` 示例适配（`Core/` 下的 module 化改造，规格见 `docs/specs/mishiduobao-efw-refactor/`）——不纳入本规格的提交与验收。

v1 交付物：

1. `efw/catalog/components.json`：组件类型字典
2. `efw_studio/studio/`：CLI 实现（Python，不复用旧 `efw_studio/project.py` 的 API）
3. `examples/line_car/`：循迹小车黄金样例（工程模型 + 用户源码）
4. `tests/studio/`：catalog 一致性、CLI、生成、校验、端到端测试

初稿列为「暂缓接入」的三项，有两项完整落地、一项只落地增量部分（对齐契约 §9.2）：

| 已追加完成 | 落点 |
|---|---|
| `.ioc` 引脚与外设解析 | `import` 只读清单 + 外设映射为 HAL 组件 + `import --sync` 漂移检测（T16 / T17） |
| Keil `.uvprojx` 增量读写 | `keil --write` / `keil --build`（T14 / T15） |
| `arm-none-eabi` 交叉编译 | elf/bin/hex/map 与尺寸报告（T13） |
| 资源互斥校验 | catalog `resources` 声明 + `check` 报 `RESOURCE_CONFLICT`（T18） |

仍不做（对齐契约 §8「明确不做」与 §9.1「仍暂缓」）：

| 不做 | 说明 |
|---|---|
| `.ioc` 复用模式（AF）映射为组件 | 职责边界：引脚功能由 CubeMX 的 `MX_*_Init` / `HAL_*_MspInit` 配置，组件只通过 `bus_id` 引用外设句柄 |
| `.ioc` 时钟树解析 | 职责边界：`SystemClock_Config()` 是唯一真相，EFW 只按 `flash_kb` / `ram_kb` 写链接脚本 |
| 完整改写现有 Keil 工程的分散加载与调试配置 | 链接脚本、调试器与烧写配置由 Keil 维护，EFW 不接管 |
| UI / 桌面端改动 | `efw_studio/ui`、`desktop/` 冻结 |
| LiteTune 运行期调参 | 未验证，不接入 |

## 2. 契约修订点（需确认）

契约是初稿，实现中遇到与库事实不符的两处，按以下方式修正，并在契约变更记录中补一行：

| 编号 | 契约原文 | 实际问题 | 本规格做法 |
|---|---|---|---|
| A1 | `emit.ops_symbol` 指向库预置 ops 符号（如 `efw_sensor_line_tracking_ops`） | 库没有任何预置 ops 实例，ops 必须按实例生成（生成契约 §9.1） | `emit` 增加 `ops_type`、`ctx_type`、`ctx_buffer`、`callbacks`；`ops_symbol` 改为模板 `"{id}_ops"`，由生成器实例化 |
| A2 | `.ctx = &line1_ctx` | `efw_device_base_t.ctx` 是 `void *`；用户对象在另一编译单元且类型未知，`&` 会得到不兼容指针 | 用户提供 `void *<id>_ctx`（外部链接），生成代码写 `.ctx = <id>_ctx` |
| A3 | 示例头文件路径 `efw/compute/algorithm/pid.h`、`efw/devices/...` | 实际布局为 `efw/algorithm/...`、`efw/device/...` | catalog 一律使用真实路径 |
| A4 | 生成入口固定调用 `efw_app_prepare/app_start/app_step` | `efw_app_*` 仅在 `EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER` 时声明 | 两者都开启时生成 app runtime 版本；否则生成 `efw_init()` 直连版本 |
| A5 | 一致性测试断言 `ops_symbol` 在头文件中声明 | 同上，实例符号不在头文件 | 改为断言 `emit.header` 存在、`emit.ops_type`/`emit.ctx_type` 在该头文件中出现、`params[].maps_to` 在 config.h 中存在 |
| A6 | 用户按 ops 签名实现回调（带 `void *ctx`） | C 无反射，无法从用户函数名自动推导签名；`void *ctx` 对多数实现无意义 | 用户只写 kind 级**自然签名**；生成器生成适配层、可选回调弱符号与默认 ctx；`impl.<slot>` 可显式命名 |
| A7 | `build` 只做宿主验证 | 产物无法证明能编译到目标核，也没有尺寸门禁 | `target.toolchain=arm-none-eabi` 时生成 startup/linker/platform，产出 ELF/BIN/HEX 并报告 Flash/RAM；不含厂商 HAL，不替代真实工程 |
| A8 | 直接改写 Keil `.uvprojx` | 工程格式版本多、无真实 Keil 验证，写坏用户工程代价高 | 先输出 `efw keil` 清单；`--write` 只做增量：EFW 分组 + IncludePath + Define，保留其它节点，幂等；不新建工程、不改链接/调试配置 |

`components.json` 的读入侧对未知字段一律保留（前向兼容），但生成器只消费上述字段。

## 3. 组件目录

位置：`efw/catalog/components.json`
顶层：`{ "schema": 1, "efw_version": "0.12.0", "components": [...] }`

### 3.1 条目公共字段

```
id, kind, title, version, requires{modules, components},
io (设备类必填，其余 null), params[] (scope 强制), emit, resources[]
```

`emit` 字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| `header` | 是 | 相对 `efw/include` 的头文件路径 |
| `ops_type` | 是 | 生成的 ops 结构体类型（`efw_sensor_ops_t` 等） |
| `ops_symbol` | 是 | 实例符号模板，固定 `"{id}_ops"` |
| `register` | 是 | 注册函数名 |
| `callbacks` | 视类型 | 需要绑定的回调字段名数组，默认符号 `<id>_<字段>` |
| `ctx_type` | 算法必填 | 算法状态结构体（由生成器静态分配） |
| `ctx_buffer` | 可选 | `{ "field": "buffer", "size_param": "capacity", "c_type": "float" }` |

### 3.2 条目清单

传感器（`kind=sensor`，`requires.modules=["hal","sensor"]`）：

| id | header | io | instance params |
|---|---|---|---|
| `sensor.line_tracking` | `efw/device/sensor/line_tracking.h` | main `hal` 必填 | `channel_count` int 1..8 default 8 |
| `sensor.imu` | `efw/device/sensor/imu.h` | main `hal`/`comm` 必填 | `channel_count` int 1..16 default 3 |
| `sensor.encoder` | `efw/device/sensor/encoder.h` | main `hal` 必填；extra `phase_b` `hal` 可选 | `channel_count` int 1..4 default 1 |
| `sensor.ultrasonic` | `efw/device/sensor/ultrasonic.h` | main `hal` 必填；extra `trig` `hal` 可选 | `channel_count` int 1..2 default 1 |
| `sensor.custom` | `efw/device/sensor/custom.h` | main `hal`/`comm` 可选 | `channel_count` int 1..16 default 1 |

`callbacks = ["init","read"]`，`ops_type = efw_sensor_ops_t`，`register = efw_sensor_register`。

`config` 参数：

| 组件 | key | maps_to | default | min/max |
|---|---|---|---|---|
| `sensor.line_tracking` | `channels` | `EFW_LINE_TRACKING_MAX_CHANNELS` | 8 | 1/8 |

执行器（`kind=actuator`，`requires.modules=["hal","actuator","actuator_motor"]`）：

| id | header | io | callbacks | params |
|---|---|---|---|---|
| `actuator.motor` | `efw/device/actuator/motor.h` | main `hal` 必填；extra `dir`/`en` `hal` 可选 | `["init","enable","disable","write"]` | 无 |

`ops_type = efw_actuator_ops_t`，`register = efw_actuator_register`。

通信（`kind=comm`，`requires.modules=["hal","comm"]`，`ops_type=efw_comm_ops_t`，`register=efw_comm_register`）：

| id | header | io | callbacks | params |
|---|---|---|---|---|
| `comm.uart` | `efw/comm/comm.h` | main `hal` 必填 | `["open","close","send","recv"]` | 无 |

comm 实例没有独立 IO 句柄：生成器把 `io.main` 的实例名写入 `ops.hal_name`（如 `"uart1"`），由 comm 注册表在注册时校验对应 HAL 已存在。注册顺序固定为 HAL → comm → sensor → actuator → algorithm。

算法（`kind=algorithm`，`io=null`，`ops_type=efw_algo_ops_t`，`register=efw_algo_register`，`callbacks=[]`）：

| id | header | requires.modules | ctx_type | instance params (default) |
|---|---|---|---|---|
| `algo.pid` | `efw/algorithm/control/pid.h` | `["algorithm","algo_pid"]` | `efw_pid_t` | kp 1.0, ki 0.0, kd 0.0, kff 0.0, integral_min 0.0, integral_max 0.0, out_min -1000.0, out_max 1000.0, anti_windup false |
| `algo.moving_average` | `efw/algorithm/filter/moving_average.h` | `["algorithm","algo_moving_avg"]` | `efw_moving_avg_t` | capacity int 1..64 default 8；`ctx_buffer={field:"buffer",size_param:"capacity",c_type:"float"}` |
| `algo.low_pass` | `efw/algorithm/filter/low_pass.h` | `["algorithm","algo_low_pass"]` | `efw_low_pass_t` | alpha float 0..1 default 0.1 |
| `algo.ramp` | `efw/algorithm/control/ramp.h` | `["algorithm","algo_ramp"]` | `efw_ramp_t` | rise_rate float >0 default 100.0, fall_rate float >0 default 100.0 |
| `algo.encoder_speed` | `efw/algorithm/estimator/encoder_speed.h` | `["algorithm","algo_encoder_speed"]` | `efw_encoder_speed_t` | pulses_per_unit float >0 default 1000.0 |
| `algo.attitude_complementary` | `efw/algorithm/estimator/attitude_complementary.h` | `["algorithm","algo_attitude_complementary"]` | `efw_attitude_complementary_t` | alpha float 0..1 default 0.98 |

HAL（`kind=hal`，`requires.modules=["hal"]`，`io=null`，`ops_type=efw_hal_ops_t`，`register=efw_hal_register`，`callbacks=["init","read","write","ioctl"]`，instance param `bus_id` int 0..255 default 0）：

`hal.gpio`、`hal.timer`、`hal.adc`、`hal.pwm`、`hal.i2c`、`hal.spi`、`hal.uart`、`hal.custom`，header 均为 `efw/hal/hal.h`。

`comm.uart` 是 v1 唯一的 `kind=comm` 条目；`io.roles` 仍允许 `comm`，引用时按工程内组件校验。

### 3.3 一致性测试（`tests/studio/test_catalog.py`）

1. 每个 `emit.header` 文件存在
2. `emit.ops_type` 与 `emit.ctx_type` 在该头文件或其直接包含的基类头中出现
3. 每个 `scope=config` 参数的 `maps_to` 在 `efw/include/efw/core/config.h` 中存在
4. 每个参数都有 `scope` 且为 `config|instance`
5. `id` 匹配 `[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+`，且 `id` 前缀等于 `kind`
6. `instance` 参数名与对应 ctx/ops 结构体字段同名

## 4. CLI 包结构

新增包 `efw_studio/studio/`，入口 `python -m efw_studio.studio`：

```
efw_studio/studio/
  __init__.py
  __main__.py        # 调用 cli.main()
  cli.py             # argparse、命令分派、退出码
  errors.py          # StudioError、错误码常量、JSON Pointer 工具
  output.py          # text / json 双呈现、排序、警告横幅
  model.py           # efw.project.json 读写、原子写、结构校验
  catalog.py         # components.json 读取、查找、默认值展开
  checker.py         # 三层校验
  generator.py       # 模板渲染、USER CODE 合并、manifest、--check/--dry-run
  builder.py         # 宿主 CMake + GCC 构建与诊断归一
  doctor.py          # 环境检查
  templates.py       # 生成文件模板（C/H/CMake 字符串）
  ids.py             # id/宏名/符号名校验与派生
```

约束：

- 不 import `efw_studio/project.py`、`service.py`、`registry.py`
- 不写 `efw/` 下任何文件（catalog 除外）
- 所有写操作：临时文件 + `os.replace`；失败时磁盘零变化
- JSON 写回保持 2 空格缩进、UTF-8、LF、末尾换行；未知字段原样保留

## 5. 命令与行为

### 5.1 命令表

| 命令 | 关键参数 | 行为 |
|---|---|---|
| `new` | `--name --target --core --flash --ram [--app] [--in-place]` | 生成 `efw.project.json`；非 in-place 时另建 `Core/Src/main.c` 与 `generated/` 占位（不生成内容） |
| `ls` | `[--json]` | 按 id 排序列出实例：id/type/main io/参数条数 |
| `show` | `--id` | 输出单个实例完整 JSON（含 catalog 默认值展开） |
| `add` | `--type --id [--if-not-exists]` | 从 catalog 填默认参数；设备类 `io` 置空 |
| `rm` | `--id` | 删除实例；被 `requires.components` 引用时报 `UNKNOWN_COMPONENT` 并在 hint 列出引用者 |
| `bind` | `--id --main [--extra a,b]` | 只改 io；格式 `<kind>:<name>` |
| `set` | `--id --param k=v ...` 或 `--module k=v` 或 `--capacity k=n` | 只改对应字段 |
| `patch` | `--file [--dry-run]` | 四种 op 原子批量应用；不进常用 help |
| `check` | `[--json]` | 三层校验，warnings 不阻断 |
| `gen` | `[--check] [--dry-run] [--json]` | 渲染生成物 |
| `diff` | `[--json]` | 等价 `gen --check --json` 的差异视图 |
| `build` | `[--verbose] [--json]` | 宿主 CMake + GCC 构建 |
| `doctor` | `[--json]` | 环境检查 |
| `catalog list/show` | `[--kind]` / `<id>` | 只读目录 |
| `schema` | — | 输出命令/参数/返回结构描述 |

`--json` 为全局参数，位置在子命令后也接受；始终显式，不做 TTY 探测。

### 5.2 退出码

`0` 成功；`1` 业务失败；`2` 用法错误；`3` 环境错误（缺 cmake/gcc、库路径无效）；`4` 未预期异常（打印 traceback 到 stderr）。

### 5.3 错误与警告结构

```python
{"code": "MODULE_DISABLED", "path": "/components/0/type",
 "message": "...", "hint": "efw set --module hal=1"}
```

- 排序：`path` 字典序，`path` 缺省排最后
- 文本模式第一行结论，随后缩进详情；错误 `✗`，警告 `!`，成功 `✓`
- `path` 统一 JSON Pointer，转义 `~`→`~0`、`/`→`~1`

## 6. 工程模型

`model.py` 职责：

1. `load(path)`：读 JSON、`schema` 检查（`SCHEMA_VERSION`）、必填与类型（`SCHEMA_INVALID`）、id 唯一与格式（`DUPLICATE_ID`/`BAD_ID`）
2. `save_atomic(path, data)`：同目录临时文件 + `os.replace`
3. `pointer(path_parts)`：生成 JSON Pointer
4. 读写均保留未知字段与原有键顺序（`json.load` 保持插入顺序）
5. `--dry-run` 输出 `[{op, path, value}]` 形式的变更摘要（不是 RFC6902，仅供人读）

默认值：

- `sources.app` 缺省 `Core/Src/main.c`
- `sources.generated_dir` 缺省 `generated`
- `components` 缺省 `[]`
- `modules`/`capacity` 缺省 = 库默认（不写回文件）

## 7. 校验（checker.py）

按契约错误码实现，顺序：

**结构层**：`SCHEMA_INVALID`、`SCHEMA_VERSION`、`BAD_ID`、`DUPLICATE_ID`

**引用层**：

| 检查 | 错误码 |
|---|---|
| `type` 不在 catalog | `UNKNOWN_COMPONENT` |
| `io.main` 必填但缺失 | `IO_REQUIRED` |
| `io` 引用的 `<kind>:<name>` 无对应组件或 kind 不符 | `UNKNOWN_IO` |
| `io.extra` 超 catalog 声明数或 `EFW_MAX_DEVICE_EXTRA_IO` | `TOO_MANY_EXTRA` |
| `requires.components` 未满足 | `UNKNOWN_COMPONENT` |

**语义层**：

| 检查 | 错误码 |
|---|---|
| 参数不在 catalog | `UNKNOWN_PARAM` |
| `config` 参数写进实例 `params` | `SCOPE_MISMATCH` |
| 值类型不符 | `PARAM_TYPE` |
| 越界 / enum 非法 | `PARAM_RANGE` |
| `requires.modules` 被关闭 | `MODULE_DISABLED` |
| 同类实例数超 `capacity` | `CAPACITY_EXCEEDED` |
| `core` 不在 `cortex-m3/m4/m7` | `TARGET_UNSUPPORTED` |
| `sources.app` 或 `impl.file` 不存在 | `SOURCE_MISSING` |

**提示层（warning）**：`PARAM_IS_DEFAULT`（实例参数等于 catalog 默认值）、`UNUSED_COMPONENT`（无任何 `requires.components` 引用且无 IO 绑定的算法实例）、`GENERATED_EXTRA_FILE`（`generated/` 下存在 manifest 之外的文件）。

`MODULE_DISABLED` 的 `hint` 必须给出可直接执行的 `efw set --module ...` 命令。

## 8. 生成（generator.py）

### 8.1 产物

```
<generated_dir>/
  efw_user_config.h
  efw_generated.h
  efw_generated.c
  efw_app_entry.h
  efw_app_entry.c
  CMakeLists.txt
  .efw-manifest
```

`<generated_dir>` 取自 `sources.generated_dir`（默认 `generated`）。

### 8.2 内容契约

**文件头**（每个生成文件，C 注释）：

```
/* ------------------------------------------------------------------
 * 本文件由 efw-studio 生成，请勿手工编辑。
 * 生成器 : efw-studio 0.1.0
 * EFW    : <catalog.efw_version>
 * 来源   : efw.project.json  sha256:<前 8 位>
 * 重新生成: efw gen
 * ------------------------------------------------------------------ */
```

无时间戳。

**`efw_user_config.h`**：解析 `efw/include/efw/core/config.h` 的 `#ifndef EFW_* / #define EFW_* <值>` 得到默认表；只输出与默认值不同的 `modules`/`capacity` 项，并加包含守卫。

**`efw_generated.h`**：

```c
#include "efw/core/common.h"
#include "efw/core/handle.h"
extern efw_sensor_handle_t g_efw_line1_handle;
void efw_generated_reset(void);            /* 清空 handle 缓存 */
efw_status_t efw_generated_register(void); /* 绑定 IO + 注册 + 解析 handle */
```

**`efw_generated.c`**：

1. 按 catalog 的 `emit.header` include
2. 设备/HAL 的用户符号声明与适配层：
   - `extern efw_status_t <id>_<cb>(...)`（**自然签名**：kind 级默认，`emit.data_type` 可覆盖数据形态）
   - 可选生命周期回调与 `void *<id>_ctx` 由生成器提供 `EFW_STUDIO_WEAK` 默认定义，用户同名强符号即可覆盖
   - 每个回调生成 `static efw_status_t <id>_<cb>_cb(void *ctx, ...)` 适配层，负责 ctx 丢弃与类型/长度校验；ops 只引用适配层
3. 算法实例静态存储：`static <ctx_type> <id>_ctx;`（带参数初始化）；如有 `ctx_buffer`，先 `static <c_type> <id>_buffer[<size>];` 再 `.field = <id>_buffer`
4. 每个实例一个 `static <ops_type> <id>_ops = { ... }`（设备类非 const，便于注册前写 IO）
5. `efw_generated_reset()`：handle 清零
6. `efw_generated_register()` 分阶段：
   - 阶段 1：注册 HAL（`efw_hal_register`）
   - 阶段 2：为设备解析 IO：`efw_hal_get_handle("<name>", &h)` → `efw_io_handle_from_hal(h)`；`comm:` 同理
   - 阶段 3：注册传感器/执行器
   - 阶段 4：注册算法
   - 阶段 5：`*_get_handle("<id>", &g_efw_<id>_handle)`
   - 任一步失败立即返回该 `efw_status_t`
7. 组内按 `id` 字典序输出

**`efw_app_entry.c`**：

- 含三个用户区：`EFW_INCLUDES`、`EFW_SETUP`、`EFW_LOOP`
- `efw_app_boot()`：`efw_app_prepare(&g_efw_app, efw_platform_host_init)` → 按启用模块调用 `efw_hal_registry_init` / `efw_comm_registry_init` / `efw_sensor_registry_init` / `efw_actuator_registry_init` / `efw_algo_registry_init`（顺序固定）→ `efw_generated_register()` → 用户 SETUP → `efw_app_start(&g_efw_app)`
- `efw_app_tick()`：`efw_app_step(&g_efw_app)` → 用户 LOOP
- `module`/`scheduler` 任一关闭时（A4）：用 `efw_init()` + 上述 registry_init + register，`efw_app_tick()` 只执行用户 LOOP。文件内用 `#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER` 分派，保证同一份生成代码在两种裁剪下都能编译
- 不生成 `while (1)`

**`CMakeLists.txt`**：C11、`-Wall -Wextra -Werror`、`-DEFW_USER_CONFIG="efw_user_config.h"`；源文件 = 生成的两个 `.c` + `efw/src/efw_all.c` + 工程内 `sources.app` + 所有 `impl.file`；include = `generated/`、`efw/include`、`sources.include_dirs`。

**`main.c`**（`new` 或首次 `gen` 创建，之后为用户所有）：`#include "efw_app_entry.h"`，两个用户区 `EFW_INCLUDES`/`EFW_SETUP`，`main` 内 `efw_app_boot()` + `for(;;) efw_app_tick();`。

**`Core/Src/<id>_impl.c`**（首次 `gen`/`add` 创建，之后从不覆盖）：只生成**必需槽位**的自然签名骨架（hal `read/write`、comm `send/recv`、sensor `read`、actuator `write`），可选槽位以注释列出；不定义 ctx。

### 8.3 USER CODE 合并

1. 目标文件不存在 → 模板渲染
2. 存在 → 提取所有成对 `/* USER CODE BEGIN EFW_X */ ... /* USER CODE END EFW_X */` 内容
3. 标记不成对/嵌套/跨区 → `USER_REGION_BROKEN`（含文件名与行号），**不写任何文件**
4. 渲染模板（区内留空）→ 按区名回填 → 原子写
5. 旧区在新模板中不存在 → 内容追加到 `<generated_dir>/.efw-orphan`，warning `USER_REGION_DROPPED`（文本提示，不阻断）

### 8.4 确定性与哈希

- 组件按 `id` 排序，换行固定 `\n`，浮点统一 `%.1f`（整数值补 `.0`）并带 `f` 后缀
- 不读环境变量、时钟、目录顺序
- `sha256` 输入：`{"schema", "efw.version", "target", "modules"(差异项), "capacity"(差异项), "components"(规范化排序), "used_catalog"(用到的条目), "generator"}`；字段按 key 排序后 `json.dumps(..., sort_keys=True, separators=(",",":"))`

### 8.5 `gen --check`

- 渲染到临时目录，与 `<generated_dir>` 逐文件比对
- 比对前两侧 `\r\n` → `\n`
- 含用户区的文件把区内内容替换为 `/*USER*/` 占位符后再比
- 不一致 → 每文件一条 `GENERATED_MODIFIED`，退出 1
- 临时目录用 `tempfile.mkdtemp` + `shutil.rmtree`，不落在工程内

### 8.6 manifest 与孤儿清理

`.efw-manifest` 内容：`{"schema":1,"files":[...相对路径...]}`。生成完成后删除「manifest 有、本次无」的文件；manifest 之外的文件不动。`--dry-run` 打印将写/删的文件清单，不落盘。

## 9. 构建（builder.py）

1. 检查 `cmake` 与 `gcc`（Windows 依次尝试 `gcc`、`cc`、`clang`）；缺失 → `TOOLING`，退出 3
2. 在 `<root>/build/` 执行 `cmake -S <generated_dir> -B build -DCMAKE_BUILD_TYPE=Debug`，再 `cmake --build build`
3. 完整日志写 `build/build.log`
4. 诊断解析：`<file>:<line>:<col>: (error|warning): <msg> [<code>]`；无位置的行含 `undefined reference`/`ld returned` → `code=LINK`
5. `--json` 输出契约 §4.3 结构；文本模式输出 `✗ 构建失败：N 错误，M 警告` + 前 10 条诊断 + 日志路径
6. `--verbose` 在 stderr 回放完整日志

## 10. `doctor`

检查项（每项 `{name, ok, detail, hint}`）：

| 项 | 失败码 |
|---|---|
| Python ≥ 3.9 | `TOOLING` |
| `cmake`、`gcc` 可执行 | `TOOLING` |
| `efw.path` 下存在 `include/efw/efw.h` 与 `src/efw_all.c` | `LIB_NOT_FOUND` |
| catalog 可解析且 schema 受支持 | `SCHEMA_VERSION` |
| 当前目录有 `efw.project.json`（没有则提示 `efw new`，不视为失败） | — |

成功输出逐项 `✓`，失败项附 `hint`；有失败项退出 1（环境类失败退出 3）。

## 11. 黄金样例：`examples/line_car/`

```
examples/line_car/
  efw.project.json
  Core/Src/main.c
  Core/Src/adc1_impl.c
  Core/Src/pwm1_impl.c
  Core/Src/line1_impl.c
  Core/Src/motor_l_impl.c
  Core/Src/motor_r_impl.c
```

工程模型：

```json
{
  "schema": 1,
  "efw": { "path": "../../efw" },
  "target": { "mcu": "stm32f103c8", "core": "cortex-m3", "toolchain": "gcc", "flash_kb": 64, "ram_kb": 20 },
  "modules": { "comm": false },
  "components": [
    { "id": "adc1",    "type": "hal.adc" },
    { "id": "pwm1",    "type": "hal.pwm" },
    { "id": "line1",   "type": "sensor.line_tracking", "io": { "main": "hal:adc1" }, "params": { "channels": 8, "channel_count": 8 }, "impl": { "file": "Core/Src/line1_impl.c" } },
    { "id": "motor_l", "type": "actuator.motor", "io": { "main": "hal:pwm1" }, "impl": { "file": "Core/Src/motor_l_impl.c" } },
    { "id": "motor_r", "type": "actuator.motor", "io": { "main": "hal:pwm1" }, "impl": { "file": "Core/Src/motor_r_impl.c" } },
    { "id": "pid_line","type": "algo.pid", "params": { "kp": 1.2, "ki": 0.05, "kd": 0.0 } }
  ],
  "sources": { "app": "Core/Src/main.c" }
}
```

`adc1_impl.c` / `pwm1_impl.c` 提供可编译的宿主空实现（读返回固定值、写返回 `EFW_OK`）；`line1_impl.c` 用固定 8 路读数填充 `efw_line_tracking_data_t`；两个电机写回调打印到 `stderr` 并返回 `EFW_OK`（宿主验证用，注释说明移植时替换）。

## 12. 测试

`tests/studio/`（标准库 `unittest`，无新依赖）：

| 文件 | 覆盖 |
|---|---|
| `test_catalog.py` | catalog 一致性 6 条 |
| `test_cli.py` | 命令增删改查、`--json`、退出码 0/1/2、幂等、`--dry-run`、失败时文件不变 |
| `test_check.py` | 每个错误码至少 1 个用例 |
| `test_gen.py` | 字节级确定性、`--check` 命中、用户区保留、`USER_REGION_BROKEN`、`.efw-orphan`、manifest 清理、CRLF 归一 |
| `test_e2e_line_car.py` | 复制样例到临时目录 → `check` → `gen` → `gen --check` → 再 `gen` 字节相同 → `build`（无工具链时 `skipTest`） |

运行命令：

```
python -m unittest discover -s tests/studio -v
```

## 13. 验收标准

1. 上述测试全绿；无工具链时 build 用例显式 skip 并打印原因
2. 黄金样例 `check`/`gen`/`gen --check` 均退出 0
3. 连续两次 `gen` 的 `generated/` 字节完全一致
4. 手改 `generated/efw_generated.c` 后 `gen --check` 退出 1 并只报该文件
5. 破坏 `efw_app_entry.c` 的 USER CODE 标记后 `gen` 退出 1、磁盘无变化
6. `git status` 中除「§1 范围外」的既有改动外，只包含本规格列出的文件
7. 本规格不修改 `efw_studio/ui/`、`desktop/`、`efw/src`、`efw/include`；范围外的既有改动保持原样，既不回退也不纳入本规格提交

## 14. 实施顺序

见 `tasks.md`（T1–T9），每项完成后更新任务状态并跑该任务的验证命令。
