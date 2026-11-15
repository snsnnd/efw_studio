---
contract: studio-generation
status: draft
created_at: 2026-11-15
scope: efw-studio v1
depends_on: [studio-project-schema, studio-catalog-schema]
---

# 生成契约

## 1. 总原则

> **生成物是“可再生资产”，用户代码是“不可再生资产”。两者物理隔离，永不互相覆盖。**

由此推出三条不可违背的规则：

1. 事实源永远是 `efw.project.json`，生成物不是
2. 生成目录禁止手改；`USER CODE` 区之外的内容每次都会被覆盖
3. 生成器宁可失败，也不静默丢弃用户写的内容

## 2. 目录与产物

```
efw.project.json
generated/
  efw_user_config.h      编译期配置（只写与默认值不同的项）
  efw_generated.h        handle 的 extern 声明、setup 函数声明
  efw_generated.c        组件 ops 实例 + 注册 + 绑定
  efw_app_entry.c/h      生命周期入口（含 USER CODE 区）
  CMakeLists.txt         构建描述（宿主或目标）
  startup.c              仅 arm-none-eabi：向量表与启动代码
  linker.ld              仅 arm-none-eabi：按 flash_kb/ram_kb 生成的 MEMORY 布局
  efw_target_platform.h/.c  仅 arm-none-eabi：SysTick 计时与临界区
  .efw-manifest          上次生成的文件清单
build/                   宿主构建产物（gitignore）
build-target/            目标构建产物（gitignore）
```

`generated/` 与 `build/` 均不入版本控制。

## 3. 文件归属（混合模式）

判断标准：文件里是否存在“必须由人插在特定位置”的代码。有则用 `USER CODE` 区，没有则纯生成。

| 文件 | 模式 | 手改区外 | 手改区内 | 生成时行为 |
|---|---|---|---|---|
| `efw_user_config.h` | 纯生成 | 禁止 | — | 整体覆盖 |
| `efw_generated.h` | 纯生成 | 禁止 | — | 整体覆盖 |
| `efw_generated.c` | 纯生成 | 禁止 | — | 整体覆盖 |
| `efw_app_entry.c` | 用户区 | 禁止 | 允许 | 区外覆盖，区内保留 |
| `efw_app_entry.h` | 纯生成 | 禁止 | — | 整体覆盖 |
| `CMakeLists.txt` | 纯生成 | 禁止 | — | 整体覆盖 |
| `startup.c` / `linker.ld` / `efw_target_platform.*` | 纯生成 | 禁止 | — | 整体覆盖（仅目标构建） |
| `Core/Src/main.c` | 首次创建 + 用户区 | 禁止 | 允许 | 区外覆盖，区内保留 |
| `Core/Src/*_impl.c` | 用户所有 | 允许 | 允许 | 从不触碰 |

对用户的一句话规则：**有 `USER CODE` 标记的地方随便写，其余地方改了会被覆盖。**

### 3.1 为什么 `main.c` 也要用户区

它需要 `USER CODE` 区放启动前的板级初始化；但它同时包含生成器维护的调用骨架，所以不能整体交给用户。

### 3.2 用户文件只创建一次

`efw new` / `efw add` 时若文件不存在则按模板创建；已存在则跳过，永不覆盖。这类文件完全属于用户。

`efw new --in-place` 下不创建 `main.c`：用户已有工程，生成器只写 `efw.project.json`，后续 `efw gen` 也只写 `generated/`。工程文件里的 `in_place: true` 是这一约定的标记，`gen` 据此跳过 `sources.app` 的补建。

## 4. USER CODE 区

### 4.1 标记格式

```c
/* USER CODE BEGIN EFW_SETUP */
  /* 用户在此写初始化代码 */
/* USER CODE END EFW_SETUP */
```

- 区名统一以 `EFW_` 前缀，避免与 CubeMX 的 `USER CODE BEGIN 0` 等默认区重名
- 标记必须成对、不得嵌套、不得跨函数
- `efw_app_entry.c` 提供三个区：`EFW_INCLUDES`、`EFW_SETUP`、`EFW_LOOP`

### 4.2 合并算法

```
目标文件不存在 → 用模板渲染
目标文件存在   → 提取全部 EFW_* 区内容
               → 渲染模板（区内留空）
               → 按区名回填
               → 原子写入
```

### 4.3 两条安全规则（优先级高于一切）

| 情况 | 处理 |
|---|---|
| 标记不成对 / 缺失 / 嵌套 | 报 `USER_REGION_BROKEN`，**拒绝生成**，不猜测 |
| 模板中删除某区（旧区在新模板里不存在） | 内容写入 `generated/.efw-orphan`，输出警告，不静默丢弃 |

第二条针对生成器类工具最常见的事故：升级后用户代码消失。本契约明确不重复该错误。

## 5. 文件头

每个生成文件头部固定三行信息：

```c
/* ------------------------------------------------------------------
 * 本文件由 efw-studio 生成，请勿手工编辑。
 * 生成器 : efw-studio 0.3.0
 * EFW    : 0.12.0
 * 来源   : efw.project.json  sha256:3f2a91c4
 * 重新生成: efw gen
 * ------------------------------------------------------------------ */
```

**不写生成时间**。时间戳会破坏字节级可复现，也会让 diff 每次都变。

## 6. 确定性

| 要求 | 实现 |
|---|---|
| 字节级可复现 | 组件按 `id` 字典序输出，不依赖 JSON 中的顺序 |
| 无时间戳 | 文件头不含时间 |
| 固定格式 | LF 换行、固定缩进、浮点统一为 `1.0` 形式 |
| 无隐式输入 | 不读环境变量、不依赖时钟、不依赖目录遍历顺序 |
| 哈希范围明确 | 只对参与生成的字段 + catalog 相关条目 + 生成器版本求哈希 |

哈希范围必须精确：包含无关字段会导致 `gen --check` 误报，漏掉相关字段会导致“改了没提示”。

## 7. `gen --check`

不使用自维护的哈希清单判断同步，那本身是第二事实源。实现方式：

```
渲染到临时目录 → 与 generated/ 逐文件比对 → 删除临时目录
  一致   → 退出 0
  不一致 → 列出差异文件，退出 1
```

含 `USER CODE` 区的文件，比对前将两侧区内内容替换为占位符，只比区外部分。

### 换行归一化

生成器一律写 `\n`（LF）。比对前把两侧内容的 `\r\n` 统一替换为 `\n`，再做逐字节比较。

原因：生成目录不入版本控制，但用户编辑器或 IDE 可能把文件改成 CRLF；若严格按字节比对，`gen --check` 会在 Windows 上误报“生成物不同步”。换行差异对 C 编译器没有影响，不应作为不同步的判据。

归一化只用于比对，写盘仍固定 LF，以保持字节级可复现。

### 前置校验

`gen` 在渲染任何文件之前先执行完整校验（与 `check` 同一套规则）。存在错误时直接失败、退出 1，`generated/` 与用户文件均不写入。

`check` 对"`gen` 会自愈的缺失"（默认路径的 `sources.app`、`impl.file` 骨架、空 `generated/`）只报提示 `SOURCE_MISSING`，不算错误。这样新工程可以先 `check` 再 `gen`，也可以直接 `gen`，顺序不再是记忆负担。

## 8. 孤儿清理

`.efw-manifest` 记录上次生成的文件清单。本次生成后：

- 删除“manifest 中有、本次不再生成”的文件
- manifest 之外的文件一律不动，`efw check` 以 `GENERATED_EXTRA_FILE` 提示

## 9. 生成代码示例

### 9.1 组件实例与自然签名

用户只写“自然签名”的函数，ops 结构体的签名由生成器提供的适配层承担：

```c
/* generated/efw_generated.c（生成，只读） */
extern efw_status_t line1_read(efw_line_tracking_data_t *out);

EFW_STUDIO_WEAK efw_status_t line1_init(void)
{
    return EFW_OK;
}

static uint8_t line1_ctx_storage;
EFW_STUDIO_WEAK void *line1_ctx = &line1_ctx_storage;

static efw_status_t line1_read_cb(void *ctx, void *out, uint16_t out_size)
{
    (void)ctx;
    if (out == NULL || out_size < sizeof(efw_line_tracking_data_t)) {
        return EFW_ERR_INVALID;
    }
    return line1_read((efw_line_tracking_data_t *)out);
}

static efw_sensor_ops_t line1_ops = {
    .base = {
        .name = "line1",
        .kind = EFW_DEVICE_KIND_SENSOR,
        .io = 0u,
        .extra_io_count = 0u,
        .extra_io = { 0u },
        .init = line1_init_cb,
    },
    .type = EFW_SENSOR_LINE_TRACKING,
    .channel_count = 8u,
    .read = line1_read_cb,
};
```

规则：

1. **自然签名由 kind 决定**，组件级 `emit.data_type` 只覆盖“数据形态”（结构体指针 vs 标量）。
2. **可选生命周期回调**（hal `init/ioctl`、comm `open/close`、sensor `init`、actuator `init/enable/disable`）以**弱符号**提供默认实现，用户不写就不占代码。
3. **默认 ctx** 由生成器以弱符号定义 `void *<id>_ctx = &<id>_ctx_storage`；用户需要私有状态时定义同名强符号即可覆盖。
4. `impl.<slot>` 可显式指定函数名；缺省为 `<id>_<slot>`。名称必须合法、全工程唯一，且不能以 `efw_` / `g_efw_` 开头。

### 9.2 用户实现文件（`Core/Src/*_impl.c`）

首次 `efw gen` 只创建**必需槽位**的函数骨架，且使用自然签名：

```c
/* 由 efw-studio 首次创建；之后归用户所有，生成器不再覆盖。 */
#include "efw/device/sensor/line_tracking.h"
#include <stddef.h>
#include <string.h>

/* 可选回调（不实现则使用生成器默认实现）：
 *   efw_status_t line1_init(void);
 */

efw_status_t line1_read(efw_line_tracking_data_t *out)
{
    if (out == NULL) {
        return EFW_ERR_INVALID;
    }
    memset(out, 0, sizeof(*out));
    return EFW_OK;
}
```

文件创建后归用户所有；生成器不会因为模板变化去“更新”它。

### 9.3 生命周期入口

```c
/* generated/efw_app_entry.c */
/* USER CODE BEGIN EFW_INCLUDES */
/* USER CODE END EFW_INCLUDES */

efw_status_t efw_app_boot(void)
{
    efw_status_t s = efw_app_prepare(&g_app, efw_platform_host_init);
    if (s != EFW_OK) return s;

    s = efw_hal_registry_init();
    if (s != EFW_OK) return s;
    /* ... 其余 registry_init，按启用的模块生成 ... */
    s = efw_generated_register();
    if (s != EFW_OK) return s;

    /* USER CODE BEGIN EFW_SETUP */
    /* USER CODE END EFW_SETUP */

    return efw_app_start(&g_app);
}

void efw_app_tick(void)
{
    if (efw_app_step(&g_app) != EFW_OK) return;
    /* USER CODE BEGIN EFW_LOOP */
    /* USER CODE END EFW_LOOP */
}
```

**不生成 `while (1)`**：`efw_app_tick()` 由用户的定时器或主循环调用，贴合实时系统与库的单泵模型。

`main.c` 只保留三行：

```c
if (efw_app_boot() != EFW_OK) return 1;
for (;;) { efw_app_tick(); }
```

## 10. `efw_user_config.h` 的生成规则

只写与库默认值不同的项：

```c
/* 本文件由 efw-studio 生成。未列出的项取 efw/include/efw/core/config.h 的默认值。 */
#define EFW_ENABLE_COMM 0
#define EFW_ENABLE_ACTUATOR 0
#define EFW_MAX_SENSORS 8
```

这样做的好处：库升级新增开关时，老工程不会因为“缺定义”而行为漂移。

## 11. 目标构建（arm-none-eabi）

`target.toolchain = "arm-none-eabi"` 时，`gen` 额外生成 4 个裸机文件，`build` 走交叉编译：

| 文件 | 作用 |
|---|---|
| `startup.c` | 16 项内核向量表（0 栈 / 1 复位 / 15 SysTick）、`.data` 搬运、`.bss` 清零、进入 `main` |
| `linker.ld` | MEMORY 由 `target.flash_kb` / `target.ram_kb` 生成，`ENTRY(Reset_Handler)` |
| `efw_target_platform.h` | `efw_platform_bare_init()` 声明 |
| `efw_target_platform.c` | SysTick 1ms 计时、PRIMASK 临界区、`dmb`、IPSR 判定 |

`efw_app_entry.c` 此时调用 `efw_platform_bare_init()`，不再引入宿主平台头。

例外：工程已通过 `sources.platform_init` 指向自己的板级入口（`import` 在 `Core/Src` 找到 `efw_platform_*` 即属此类）时，`efw_app_entry.c` 直接调用该函数，`efw_target_platform.c` 只生成不参与构建——否则会与 CubeMX `stm32f1xx_it.c` 的 `SysTick_Handler` 重复定义。判断依据是 `platform_init` 是否仍为缺省宿主入口。

`build` 使用 `build-target/`，成功后产出 `efw_app.elf/.bin/.hex/.map`，并用 `arm-none-eabi-size` 打印 Flash/RAM 占用。体积超限由链接脚本的 MEMORY 区域直接拒绝（`region ... overflowed`）。

约束：

- 目标构建**不含厂商 HAL**，编译定义固定 `EFW_ENABLE_HAL_STM32=0`
- 计时主频按 `EFW_STUDIO_CPU_HZ`（默认 8 MHz），板级需自行覆盖
- 这是编译/链接/尺寸门禁，不替代真实工程（CubeMX/Keil）的时钟、引脚与外设初始化

## 12. Keil 集成

v1 不新建 `.uvprojx`，也不重排已有工程；只提供清单，并可把缺失项**增量**并入受支持的 MDK 工程：

```
efw keil                            # 人读清单
efw keil --json                     # 程序可消费
efw keil --uvprojx mdk/demo.uvprojx # 预览将并入的增量
efw keil --uvprojx mdk/demo.uvprojx --write
efw keil --write                    # 自动定位工程内唯一 .uvprojx
```

清单包含：

| 键 | 内容 |
|---|---|
| `sources` | 需要加入 Keil 工程的 `.c` 文件（`efw_generated.c`、`efw_app_entry.c`、`efw/src/efw_all.c`、`sources.app`、各设备 `impl.file`）；**不含** `efw/src/platform/host.c` |
| `include_dirs` | `generated/`、`efw/include`、`efw/src` 及 `sources.include_dirs` |
| `defines` | `EFW_USER_CONFIG=<efw_user_config.h>` |
| `options` | `-std=c11`（AC6）；AC5 使用 `--c99` 且不支持 C11 运行库 |
| `notes` | 平台入口、先 `gen` 等注意事项 |
| `platform_init` / `platform_header` | 生命周期入口实际调用的平台函数与头文件 |

写入模式的边界：

- 只处理 `Targets/Target`；`--target <name>` 可限定单个目标，缺省处理全部目标
- 源文件放入 `EFW` 分组：分组不存在则创建；已存在的 `FilePath` 不重复添加（`sources.app` 若已在别的分组则跳过）
- 只向 `Cads/VariousControls/IncludePath` 与 `Define` 追加缺失项，保留原有值
- 路径按 `.uvprojx` 所在目录计算，使用 Windows 反斜杠
- 不修改分组外的其它节点、链接脚本、启动文件与调试配置；重复执行为 no-op
- XML 不合法、缺少 `Project/Targets`、`Groups` 或 `Cads/VariousControls` 时整体拒绝，不落盘

用户在 Keil 中仍需确认语言标准与目标内核（Cortex-M3/M4/M7），并提供 `sources.platform_init` 指向的板级平台函数（缺省 `efw_platform_host_init`）。`target.toolchain=arm-none-eabi` 时生成的 `linker.ld` 与 `CMakeLists.txt` 只适用于 GNU 工具链，Keil 工程应使用自己的启动文件与分散加载文件。

## 13. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-15 | 初稿：混合模式、USER CODE 规则、确定性要求 |
| 2026-11-15 | A1：ops 实例由工程生成（`static <ops_type> <id>_ops`），不再引用库内预置实例 |
| 2026-11-15 | A2：设备 `.base.ctx` 使用用户提供的外部符号 `void *<id>_ctx`；算法 `.base.ctx = &<id>_ctx` 并生成静态状态 |
| 2026-11-15 | A3：生成文件使用库真实头文件路径；`efw_user_config.h` 以 `EFW_USER_CONFIG=<efw_user_config.h>` 注入 |
| 2026-11-15 | A4：`efw_app_boot()` 按 `EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER` 选择 `efw_app_prepare/start` 或 `efw_init` |
| 2026-11-15 | 孤儿区只在真正写入时落盘，`gen --check` 与 `--dry-run` 不产生副作用 |
| 2026-11-15 | `gen` 渲染前执行完整校验，失败不落盘；可自愈的源文件缺失降为提示 |
| 2026-11-15 | 用户改写成自然签名 + 生成适配层；可选回调与默认 ctx 使用弱符号；`impl.<slot>` 显式命名 |
| 2026-11-15 | 新增目标构建：`startup.c` / `linker.ld` / `efw_target_platform.*`，`CMakeLists.txt` 走 arm-none-eabi |
| 2026-11-15 | 新增 `efw keil` 集成清单；`sources.platform_init/platform_header` 可替换宿主平台入口 |
| 2026-11-15 | 工程自带板级 `platform_init` 时不编译 `efw_target_platform.c`，`efw_app_entry.c` 直接调用板级入口 |
| 2026-11-15 | `keil --write` 增量并入 `.uvprojx`：EFW 分组、IncludePath、Define，幂等且不重排工程 |
| 2026-11-15 | `in_place: true` 的工程 `gen` 不补建 `sources.app`；`keil --write` 原子写并统一 UTF-8 声明 |
| 2026-11-15 | 生成摘要纳入 `sources`；`impl.<slot>` 函数名按 C 标识符规则校验（允许大写） |
