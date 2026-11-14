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
  CMakeLists.txt         宿主构建描述
  .efw-manifest          上次生成的文件清单
build/                   宿主构建产物（gitignore）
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
| `Core/Src/main.c` | 首次创建 + 用户区 | 禁止 | 允许 | 区外覆盖，区内保留 |
| `Core/Src/*_impl.c` | 用户所有 | 允许 | 允许 | 从不触碰 |

对用户的一句话规则：**有 `USER CODE` 标记的地方随便写，其余地方改了会被覆盖。**

### 3.1 为什么 `main.c` 也要用户区

它需要 `USER CODE` 区放启动前的板级初始化；但它同时包含生成器维护的调用骨架，所以不能整体交给用户。

### 3.2 用户文件只创建一次

`efw new` / `efw add` 时若文件不存在则按模板创建；已存在则跳过，永不覆盖。这类文件完全属于用户。

`efw new --in-place` 下不创建 `main.c`：用户已有工程，生成器只写 `efw.project.json`，后续 `efw gen` 也只写 `generated/`。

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

## 8. 孤儿清理

`.efw-manifest` 记录上次生成的文件清单。本次生成后：

- 删除“manifest 中有、本次不再生成”的文件
- manifest 之外的文件一律不动，`efw check` 以 `GENERATED_EXTRA_FILE` 提示

## 9. 生成代码示例

### 9.1 组件实例

```c
/* generated/efw_generated.c（生成，只读） */
static const efw_sensor_ops_t efw_line1_ops = {
    .base = {
        .name = "line1",
        .kind = EFW_DEVICE_KIND_SENSOR,
        .io = 0u,
        .extra_io_count = 0u,
        .extra_io = { 0u },
        .ctx = &line1_ctx,
        .init = line1_init,
    },
    .type = EFW_SENSOR_LINE_TRACKING,
    .read = line1_read,
};
```

`line1_ctx` / `line1_init` / `line1_read` 由用户实现。名称来源：

1. 默认按 `<id>_init` / `<id>_read` / `<id>_ctx` 推导
2. `project.json` 的 `impl` 字段可显式覆盖

### 9.2 生命周期入口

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

## 11. Keil 手工集成

v1 暂不导出 `.uvprojx`（接入时间见 CLI 契约的「暂缓接入」），用户在 Keil 中需手动完成一次性配置：

1. 把 `generated/` 下 2 个 `.c` 文件（`efw_generated.c`、`efw_app_entry.c`）加入工程
2. 添加 include 路径：`generated/`、`efw/include`
3. 把 `efw/src/efw_all.c` 加入工程（单编译单元入口）
4. 设置 `-std=c11`，并确认目标内核为 Cortex-M3/M4/M7

文档需在用户指南中列出这四步，这是 v1 最可能卡住新用户的地方。

## 12. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-15 | 初稿：混合模式、USER CODE 规则、确定性要求 |
