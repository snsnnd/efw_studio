# M3.5-d 规格：真实 TU 的 verified 索引与 context.initial

日期：2026-11-17
> 2026-11-19 更新：`efw_studio/migration` 与迁移盘点已删除；本文件保留为历史设计记录。

范围：`efw_studio/source`、`efw_studio/compiler`、`efw_studio/cli.py`、测试与文档。
不包含：`migrate --apply`、Keil 构建/链接、Clang、前端、`efw/**`、两个陈旧 demo 的端口清理。

## 1. 现状证据

- [c_provider.py](file:///d:/efw_studio/efw_studio/source/c_provider.py) 逐文件调用 `scan_source`；include 被清空，`SensorContext`、`RobotContext`、HAL 类型未声明，pycparser 直接失败，整个 TU 不产出事实。
- [snapshot.py](file:///d:/efw_studio/efw_studio/source/snapshot.py) 已有 `TranslationUnitSpec`/`SourceIndexRequest`/`SourceIndexProvider`，但没有任何实现接线；快照只有函数事实，没有记录字段事实。
- [resolve.py](file:///d:/efw_studio/efw_studio/compiler/resolve.py#L1186-L1239) 对非空 `context.initial` 一律报 `EFW0340 context-initial-unverified`；`fields` 固定为空。
- [codegen.py](file:///d:/efw_studio/efw_studio/compiler/codegen.py#L146-L160) 只生成 `static Ctx efw_context_x;`（零初始化）。
- 两个样本当前阻断：`component_binding_demo` 6 条（3 个函数 unverified、2 条旧端口、`scale` 属性）；`zhixianxunji` 19 条（16 个函数 unverified + 3 个 record hook 缺 context accessor）。
- `examples/zhixianxunji/mishiduobao_f103/MDK-ARM/mishiduobao_f103.uvprojx` 已声明真实 `<Define>`（`USE_HAL_DRIVER,STM32F103xB,...`）与 `<IncludePath>`。
- 本机没有 PATH 上的 gcc；WSL 内有 `arm-none-eabi-gcc` 11.x。实测 `arm-none-eabi-gcc -std=c11 ... -fsyntax-only -aux-info` 对 `app.c`、`robot_context.c`、`robot_input.c`、`line_controller.c`、`motor_control.c`、`encoder.c`、`robot_ui.c` 均成功，并输出 `:NF` 定义；`telemetry.c` 因仓库缺 `efw/core/common.h` 失败（样本/仓库问题，不由本里程碑猜测修复）。
- pycparser 能解析 `gcc -E` 输出（含 `#` 行标记），但整份 CMSIS 预处理输出会因 `__asm` 等扩展在 `cmsis_gcc.h` 失败，因此不采用“整 TU 预处理后再解析”。

## 2. 目标

1. 源码索引新增可信工具链 provider：用真实 target defines/include 做编译前语义检查，`-aux-info` 产出 verified 函数定义/声明事实。
2. 从 v2 `build` 或 v1 `platform.keil_project` 生成 EffectiveBuildContext；迁移增加 `--define` 覆盖。
3. `SourceIndexSnapshot` 增加记录字段事实；`context.initial` 可验证并生成 C 指定初始化。
4. 迁移器把 v1 `scale`（`first_record_pointer` 上下文消费）转为 `context.initial.scale`。
5. 工具链缺失/单 TU 失败时诚实降级为 discovery 并给出诊断，绝不把 regex/fallback 升级为 verified。

非目标：不企图索引 HAL 头中的函数；不自动修复样本；不实现 `apply`；不改用户未提交文件。

## 3. 决策

**D1 可信事实来源**
使用 GCC 兼容编译器的 `-fsyntax-only -aux-info`。它完成预处理、宏展开、条件编译和语义检查，输出：
`/* path:line:NF */ extern void Foo (RobotContext *context);`
只接受 `N[CF]` 标记：`F` = 定义，`C` = 声明。路径必须属于已读 `sources`，否则丢弃。这是唯一可产生 `verified` 的新来源。

**D2 工具探测**
顺序：`EFW_CC`（`shlex.split`）→ `arm-none-eabi-gcc` → `gcc`。Windows 上 PATH 缺失时探测 `wsl -e <tool> --version`。aux 输出统一使用原生临时文件；WSL 模式把路径转换为 `/mnt/<drive>/...` 再传入（Windows 捕获管道下 `/dev/stdout` 会 Permission denied）。每个 TU 一次子进程，整体 120 s、单 TU 20 s；超时记 `toolchain-timeout`。

**D3 有效构建上下文**
- v2：`build.defines` + `build.extra_include_roots` + `platform.include_roots`。
- v1：若 `platform.keil_project` 指向存在的 `.uvprojx`，读取首个 `<Target>` 的 `<TargetName>`、`<Define>`（逗号分隔）、`<IncludePath>`（分号分隔）；include 路径相对 uvprojx 所在目录解析；与 `platform.include_roots` 去重合并。
- `--define NAME=VALUE` 覆盖同名宏。缺 Keil 且无 build 时只用 `platform.include_roots`，不猜宏。

**D4 事实规范化**
aux 参数按顶层逗号切分，去掉尾随参数名，只保留类型文本；`void` 视为空参数；返回类型去掉 `extern/static/inline`。confidence 固定 `verified`。声明与定义冲突、同名多定义继续由 `build_index` 报 `EFW0212`。

**D5 降级**
- 单 TU 编译失败：该 TU 回退现有逐文件 pycparser 逻辑，并追加 **warn** `toolchain-compile-error`（TU 路径 + stderr 首行）。
- 工具链不存在：全体回退现有逻辑，追加 **warn** `tooling-missing`。
- 警告不阻断迁移；`binding-unverified` 仍是 blocker，但报告能解释原因。

**D6 记录字段事实**
对 `sources` 中的 `.h`（优先模型 `context.header`/`types[].header` 引用者）执行 `-E -P`，再用 `scan_source` 的 `types` 提取字段：
- 预处理与解析均成功 → `RecordFact.confidence = verified`；
- 否则对原文 `scan_source` → `discovery`；
- 同名记录字段矛盾 → `ambiguous` + `EFW0212 ambiguous-record`。
字段值类型沿用 `_value_type`（`f32/i32/u32/bool/...`）。

**D7 context.initial 语义**
`c_type` 允许 `Foo` 或 `struct Foo`，统一按 `Foo` 查记录事实。
- 无记录事实 → `EFW0211 context-initial-unverified`；
- 字段不存在 → `EFW0211 context-initial-field`；
- 值类型/范围不符 → `EFW0211 context-initial-type`；
- 记录/数组/嵌套字段 → `EFW0211 context-initial-unsupported`。
校验通过后 `contexts[].fields` 写真实字段，`initial` 只保留通过校验的键。

**D8 生成**
按 struct 字段顺序生成：
```c
static SensorContext efw_context_sensor1 = { .scale = 1.0f };
```
格式：`bool` → `true/false`；`i*` → 十进制；`u*` → 十进制加 `u`；`f32` → `N.Nf`。无 `initial` 时保持零初始化。

**D9 迁移 scale**
仅当同时满足：
1. v1 组件 `function_binding.context == "first_record_pointer"`；
2. v1 定义中声明了 `scale` 属性；
3. `_binding` 已确认 `uses_context` 且 `--context-type/--context-header` 有效；
才把数值 `scale` 写入 `node.context.initial`，并追加 warn `prop-to-context-initial`。
其余情况维持 `prop-unsupported`；不猜测其它属性。

**D10 指纹**
`build_hash` 纳入 defines/include roots/compiler id（工具链版本无关的声明值）。迁移 `token` 保持现有口径（模型、源码、v1/v2 注册表、显式 context、编译器版本），避免机器工具差异导致 token 漂移。

## 4. 文件级改动

| 文件 | 改动 |
|---|---|
| `efw_studio/source/toolchain.py`（新建） | `BuildContext`、`Toolchain`、`UnitIndex(ok/reason/detail/facts)`；`detect_toolchain()`、`read_keil_build()`、`build_context()`、`index_unit()`、`parse_aux_info()`、`collect_record_facts()` |
| `efw_studio/source/snapshot.py` | 新增 `FieldFact`、`RecordFact`；`SourceIndexSnapshot.records`/`find_record()`/记录索引；`build_index(..., records=())`，冲突报 `ambiguous-record` |
| `efw_studio/source/c_provider.py` | `collect_facts(files, context=None, project_root=None)`：优先 toolchain，逐 TU 降级；旧逐文件逻辑保留为 fallback |
| `efw_studio/cli.py` | `load_snapshot` 构造 build context、收集被引用头文件的记录事实、build hash 含 context；`migrate` 新增可重复 `--define` 并传给 `plan_migration` |
| `efw_studio/migration/dryrun.py` | `plan_migration(..., defines=None)`；用 Keil/平台/CLI 构造上下文；转换后按候选 `context.header`/`types[].header` 收集记录事实并重建索引供 `check_project`；合并索引 warning；`_convert_component` 实现 D9；更新模块 docstring |
| `efw_studio/compiler/resolve.py` | `_build_contexts` 实现 D7；新增字段查找与标量范围校验辅助函数 |
| `efw_studio/compiler/codegen.py` | `_context_declarations` 生成指定初始化；新增 `_initial_value` 格式化 |
| `efw_studio/compiler/pipeline.py` | `check_project` 合并 `snapshot.source_index.diagnostics`（排序后），让 EFW0212 与工具链 warning 可见 |
| `tests/compiler/test_toolchain.py`（新建） | aux 文本解析、Keil XML 读取、工具探测（缺失则 skip）、`component_binding_demo` 真实索引（无工具链 skip） |
| `tests/compiler/test_source_snapshot.py` | 记录事实合并、字段矛盾 `ambiguous-record` |
| `tests/compiler/test_resolve.py` | initial 成功、无记录事实、字段不存在、类型不符、越界 |
| `tests/compiler/test_pipeline.py` | 初始化器文本、字段顺序、bool/uint/f32 格式 |
| `tests/compiler/test_migration.py` | `scale → context.initial`（需工具链时 skip）、warn 不阻断、无 context 时仍 `prop-unsupported` |
| `docs/reports/m4-migration-inventory.md` | 重跑盘点，更新 blocker 分布与 §3.4 状态 |
| `docs/designs/blueprint-v2.md` | §23.2 补“M3.5-d 已实现 GCC aux-info provider（可选工具链）”；§9 context initial 由“待字段事实”改为已实现 |

不改 `schemas/blueprint-v2.schema.json`：`context.initial` 已是标量对象。

## 5. 验证

```powershell
.\.venv-win\Scripts\python.exe -m unittest discover -s tests\compiler -p "test_*.py"
.\.venv-win\Scripts\python.exe tools\gate.py
.\.venv-win\Scripts\python.exe -m efw_studio.cli migrate examples\component_binding_demo --dry-run --json --context-type SensorContext --context-header src/components.h
.\.venv-win\Scripts\python.exe -m efw_studio.cli migrate examples\zhixianxunji\mishiduobao_f103 --dry-run --json
.\.venv-win\Scripts\python.exe -m efw_studio.cli inventory examples --json
```

通过标准：
- gate 全 PASS；runtime 数量不减少。
- `component_binding_demo`：3 个函数全部 verified；`sensor1.context.initial == {"scale": 1}`；blocker 从 6 降到 2（仅 `processor1.raw`、`actuator1.value` 两条旧端口，保持不猜测）。
- `zhixianxunji`：blocker 从 19 降到 6（3 个 telemetry 函数因 `efw/core/common.h` 缺失仍 unverified + 3 个 context accessor）；若该头文件补齐则降到 3。
- 无工具链的机器上：不新增 error，只出现 `tooling-missing` warn；原 blocker 不变。
- `git status` 只出现本规格列出的文件；`examples/**`、`efw/**`、`efw_studio/service.py`、前端文件保持用户原状。

## 6. 风险与对策

- **工具链不可用/版本差异**：仅成功编译的 TU 才 verified；`build_hash` 记录声明宏/include/compiler id；token 不含探测结果。
- **WSL 调用慢**：每个 `.c` 一次进程，单 TU 20 s、整体 120 s；记录事实只处理被引用的头文件。
- **`-aux-info` 是 GCC 专有**：缺失时明确 warn 并保持 discovery，不伪造。
- **static 同名函数**：沿用 `build_index` 的重复定义/矛盾签名阻断，不新增特例。
- **context.initial 类型系统有限**：只接受标量字段；其余明确拒绝。

## 7. 需要确认的点

1. 采用“GCC `-aux-info` + Keil defines/includes”的可信索引方案（D1–D3）。
2. 工具链缺失/单 TU 失败时只 warn + discovery 降级，不让全项目 check 失败（D5）。
3. 只把 v1 `scale` 映射为 `context.initial.scale`，其余未声明属性继续阻断（D9）。
4. 本轮不做 `apply`、不清洗两个 demo 的旧端口。
