---
spec: efw-studio-cli-v1
created_at: 2026-11-15
---

# 任务清单

## [x] T1 组件目录

**文件**：`efw/catalog/components.json`（新建）、`tests/studio/test_catalog.py`（新建）

**内容**：按 spec §3 写 20 个条目：

- 5 个传感器：`sensor.line_tracking`、`sensor.imu`、`sensor.encoder`、`sensor.ultrasonic`、`sensor.custom`
- 1 个执行器：`actuator.motor`
- 6 个算法：`algo.pid`、`algo.moving_average`、`algo.low_pass`、`algo.ramp`、`algo.encoder_speed`、`algo.attitude_complementary`
- 8 个 HAL：`hal.gpio`、`hal.timer`、`hal.adc`、`hal.pwm`、`hal.i2c`、`hal.spi`、`hal.uart`、`hal.custom`

**验证**：`python -m unittest tests.studio.test_catalog -v`（需要 `tests/__init__.py`、`tests/studio/__init__.py`）

**完成判据**：六条一致性断言全部通过；无 `scope` 缺失。

## [x] T2 错误与输出层

**文件**：`efw_studio/studio/__init__.py`、`errors.py`、`output.py`、`ids.py`

**内容**：

- `errors.py`：`StudioError(code, path, message, hint)`；契约 §6 全部错误码常量；`pointer(*parts)` 转义；`sort_issues()`
- `ids.py`：`ID_RE`、`is_valid_id`、`symbol_for(id, suffix)`
- `output.py`：`emit_success(data, text_fn)`、`emit_failure(errors, warnings)`、JSON 序列化（`ensure_ascii=False`、2 空格）、stdout/stderr 分工、`✓/✗/!` 前缀

**验证**：`python -c "from efw_studio.studio import errors, output, ids"`

## [x] T3 工程模型

**文件**：`efw_studio/studio/model.py`

**内容**：

- `Project.load(path)` / `to_dict()`；`schema` 版本、必填、类型、id 唯一
- `save_atomic(path, data)`：同目录 `.efw.tmp` + `os.replace`
- `apply_dry_run` 变更摘要生成
- 默认值填充（`sources`、`components`）

**验证**：T4 的 CLI 用例间接覆盖；先写最小 `python -m unittest tests.studio.test_cli` 骨架。

## [x] T4 CLI 骨架与命令式命令

**文件**：`efw_studio/studio/cli.py`、`__main__.py`；`tests/studio/test_cli.py`

**内容**：

- argparse 子命令：`new ls show add rm bind set patch check gen diff build doctor catalog schema`
- 事务顺序：读 → 结构校验 → 变更 → 增量校验 → 原子写 → 摘要
- `add` 默认参数来自 catalog；`--if-not-exists`
- `bind` 解析 `hal:x`/`comm:y`
- `set` 三种形态互斥（`--id` / `--module` / `--capacity`）
- `patch` 四种 op，任一失败整批回滚，不进常用 help
- 退出码映射；未预期异常 → 4

**验证**：

```
python -m efw_studio.studio new --name demo --target stm32f103c8 --core cortex-m3 --flash 64 --ram 20
python -m efw_studio.studio add --type sensor.line_tracking --id line1 --json
python -m efw_studio.studio bind --id line1 --main hal:adc1
python -m efw_studio.studio set --id line1 --param channel_count=8
python -m efw_studio.studio ls --json
python -m efw_studio.studio rm --id line1
```

**完成判据**：成功/失败输出符合契约 §4；失败时 `efw.project.json` 无变化。

## [x] T5 校验

**文件**：`efw_studio/studio/checker.py`；`tests/studio/test_check.py`

**内容**：结构层 → 引用层 → 语义层 → 提示层（spec §7）；`errors`/`warnings` 按 `path` 排序；`GENERATED_EXTRA_FILE` 读 manifest 计算。

**验证**：每个错误码一个用例（构造最小工程）。

## [x] T6 生成

**文件**：`efw_studio/studio/generator.py`、`templates.py`；`tests/studio/test_gen.py`

**子步骤**：

1. 渲染 `efw_user_config.h`（解析 config.h 默认值，只写差异项）
2. 渲染 `efw_generated.h/.c`（按 id 排序、分阶段注册、IO 解析）
3. 渲染 `efw_app_entry.h/.c`（三个用户区、两种 runtime 分支）
4. 渲染 `CMakeLists.txt`
5. 首次创建 `main.c` 与 `<id>_impl.c`
6. USER CODE 提取/回填/`USER_REGION_BROKEN`/`.efw-orphan`
7. `.efw-manifest` 与孤儿清理
8. `--check`（临时目录 + CRLF 归一 + 用户区占位）、`--dry-run`

**验证**：`python -m unittest tests.studio.test_gen -v`；手工 `gen` 后检查 `generated/` 文件头与排序。

**完成判据**：两次 `gen` 字节一致；手改生成文件后 `--check` 退出 1；破坏用户区标记后 `gen` 退出 1 且磁盘无变化。

## [x] T7 构建与 doctor

**文件**：`efw_studio/studio/builder.py`、`doctor.py`

**内容**：spec §9、§10；诊断正则、LINK 归类、`build/build.log`、`--verbose`、工具链缺失 `TOOLING`/退出 3。

**验证**：

```
python -m efw_studio.studio doctor --json
python -m efw_studio.studio build --json
```

无工具链时确认退出 3 且 `code=TOOLING`。

## [x] T8 黄金样例

**文件**：`examples/line_car/` 全套（spec §11）

**验证**：

```
cd examples/line_car
python -m efw_studio.studio check
python -m efw_studio.studio gen
python -m efw_studio.studio gen --check
python -m efw_studio.studio build
```

**完成判据**：前三条退出 0；`build` 在工具链可用时退出 0，否则明确报 `TOOLING`。

**实测**：Windows 侧无 C 编译器，`build` 报 `TOOLING`/退出 3；WSL Ubuntu 22.04（gcc 11.4、cmake 3.22）对样例副本执行 `gen` 后 `build` 退出 0，产出 `build/efw_app`。

## [x] T9 端到端测试与收尾

**文件**：`tests/studio/test_e2e_line_car.py`

**内容**：临时目录复制样例 → `check`/`gen`/`gen --check`/二次 `gen` 字节比对 → `build`（无工具链 `skipTest`）。

**验证**：

```
python -m unittest discover -s tests/studio -v
```

**收尾**：

- 文档变更记录补 A1–A5（`docs/contracts/studio-catalog-schema.md`、`studio-generation.md`）
- 只在用户确认后提交，commit message 英文

## [x] T10 自然签名与回调适配层

**文件**：`efw_studio/studio/generator.py`、`templates.py`、`checker.py`、`efw/catalog/components.json`、`examples/line_car/Core/Src/*_impl.c`

**内容**：

1. kind 级自然签名表（hal / comm / sensor / actuator），组件用 `emit.data_type` 覆盖数据形态
2. 生成 `.c` 适配层：自然签名 → ops 签名，负责 ctx 丢弃与长度校验
3. 可选生命周期回调与默认 `void *<id>_ctx` 用 `EFW_STUDIO_WEAK` 默认实现
4. `impl.<slot>` 显式函数名映射；`IMPL_NAME_INVALID` / `IMPL_NAME_DUPLICATE` 校验
5. impl 骨架只生成必需槽位，使用自然签名，不定义 ctx
6. `examples/line_car` 四个实现文件迁移到自然签名

**验证**：`python -m unittest discover -s tests/studio -v`；WSL 下 `gen` + `build` 退出 0，二进制运行进入主循环（`timeout` 退出 124）。

## [x] T11 工程路径约束

**文件**：`efw_studio/studio/checker.py`、`errors.py`

**内容**：

1. `sources.app` / `sources.generated_dir` / `impl.file` 必须是工程内相对路径（拒绝绝对路径、盘符、`..`）→ `PATH_INVALID`
2. `sources.app` 与各组件 `impl.file`（含缺省路径）互不重复 → `PATH_DUPLICATE`
3. `gen` 在落盘前拒绝越界路径

**验证**：`python -m unittest discover -s tests/studio -v`（71 个用例）。

## [x] T12 构建源清单与新建入口路径

**文件**：`efw_studio/studio/generator.py`、`cli.py`、`templates.py`

**内容**：

1. `generated/CMakeLists.txt` 使用组件实际的 `impl.file`，不再回落到缺省 `Core/Src/<id>_impl.c`
2. `efw new --app` 在写盘前校验工程内相对路径，越界直接 `PATH_INVALID` 且不创建工程
3. `EFW_STUDIO_WEAK` 按编译器映射：GCC/Clang / AC6 → `__attribute__((weak))`，`__CC_ARM` / IAR → `__weak`

**验证**：`python -m unittest discover -s tests/studio -v`（74 个用例）；WSL 下自定义 `impl.file` 工程 `cmake` 配置 + 构建通过。

## [x] T13 交叉编译通路（arm-none-eabi）

**文件**：`efw_studio/studio/templates.py`、`generator.py`、`builder.py`、`doctor.py`、`model.py`、`cli.py`

**内容**：

1. `target.toolchain` 支持 `gcc` / `arm-none-eabi`，未知值报 `TARGET_UNSUPPORTED`
2. 目标构建生成 `startup.c`、`linker.ld`、`efw_target_platform.c/.h`；CMake 使用 `-mcpu`、`-T`、`nano.specs/nosys.specs`
3. `build` 产出 `build-target/efw_app.elf/.bin/.hex/.map` 并用 `arm-none-eabi-size` 报告占用
4. `doctor` 增加可选的 `arm-none-eabi-gcc` 检查；`new --toolchain` 选择后端

**验证**：78 个用例通过；WSL 下 `efw new --toolchain arm-none-eabi` + `add/bind/gen/build` 全流程通过，Flash 15388 B / RAM 8276 B，`ram_kb=4` 时链接器报 `region RAM overflowed`。

## [x] T14 Keil 集成清单与写入

**文件**：`efw_studio/studio/generator.py`、`keil.py`、`model.py`、`checker.py`、`cli.py`

**内容**：

1. 新增 `efw keil`：输出 sources / include_dirs / defines / options / notes / platform_init / platform_header
2. 清单不含宿主 `efw/src/platform/host.c`；目标工具链时提示 linker/CMake 仅适用于 GNU
3. `sources.platform_init` / `sources.platform_header` 可替换生命周期入口的平台函数与头文件（缺省 `efw_platform_host_init` / `efw/platform/host.h`），并纳入结构校验
4. `keil --uvprojx/--write` 增量并入已有 `.uvprojx`：EFW 分组、IncludePath、Define；保留其它节点，幂等；不新建工程
5. 新增 `KEIL_PROJECT_MISSING` / `KEIL_PROJECT_INVALID` / `KEIL_TARGET_MISSING` / `KEIL_UNSUPPORTED`

**验证**：89 个用例通过；在真实 Keil V5.39（`mishiduobao_f103` 副本）上 `--write` 后 uVision 可加载并编译 EFW 分组，重复写入字节不变；该示例自身残留的旧 API 错误与本次改动无关。

## [x] T15 Keil 构建闭环增强

**文件**：`efw_studio/studio/keil.py`、`cli.py`、`tests/studio/test_cli.py`

**内容**：

1. AC6 目标自动并入 `-Wno-unsafe-buffer-usage -Wno-padded`，AC5 不注入
2. `--write` 时扫描工程源文件，确认 `sources.platform_init` 有定义；缺失只提示
3. `keil --build [--uv4 <path>]`：调用 UV4 `-b -j0 -o` 并解析 `N Error(s), M Warning(s)`，日志落 `.uvprojx` 同目录

**验证**：98 个用例通过；真实 Keil V5.39 构建 `mishiduobao_f103` 得到 0 error / 74 warning；补齐工程侧 30 条警告后为 0 error / 44 warning，Code 保持 58402 B。

## [x] T16 `.ioc` / `.uvprojx` 元数据导入

**文件**：`efw_studio/studio/importer.py`、`cli.py`、`tests/studio/test_import.py`

**内容**：

1. 新增 `efw import [<dir|.ioc|.uvprojx>]`：原地写 `efw.project.json`，不复制或改写 CubeMX / Keil 文件
2. 读取 `.ioc` 的 `Mcu.Name` / `ProjectManager.ProjectName`，或 Keil 的 `Device` / `TargetName`
3. 按内置表推断内核与 Flash/RAM；未收录型号要求 `--mcu/--core/--flash/--ram`
4. 扫描 `Core/Src` 的 `efw_platform_*` 定义填充 `sources.platform_init`，找不到时回退 host 实现并给警告
5. 解析 `.ioc` 已启用外设（跳过 `NVIC`/`RCC`/`SYS`/`DBGMCU`）与已配置引脚（`Signal` / `GPIO_Label`），作为只读清单输出（JSON `hardware` 字段 / 文本摘要）
6. 外设映射为 HAL 组件：`USART*→hal.uart`、`I2C*→hal.i2c`、`SPI*→hal.spi`、`ADC*→hal.adc`、`TIM*→hal.timer`（有 `Channel-PWM*` 时为 `hal.pwm`），`bus_id` 取外设序号
7. 跨盘符工程（与 EFW 库不同盘）统一在 `model.relative_posix` 回退绝对路径，`import` / `gen` / `keil` 不再抛 `ValueError`
8. 带 `GPIO_Label` 的引脚映射为 `hal.gpio`，只记录 `port` / `pin`（方向、上下拉、速度、初始电平留在 CubeMX）；标签转小写 id 并自动去重；无标签引脚与无 catalog 类型的外设给 `HARDWARE_UNMAPPED` 提示
9. 映射后 HAL 实例超过 `EFW_MAX_HALS` 时自动写 `capacity.hals`（8 的整数倍），保证 `check` 直接通过

**验证**：109 个用例通过（新增导入用例覆盖外设映射、PWM 识别、GPIO 标签去重与引脚记录、容量提升、未映射提示、跨盘符回退）；对 `mishiduobao_f103` 副本实测导入出 22 个组件（`i2c1 / tim2 / pwm3 / tim4 / uart3` + 17 个 GPIO，`hals=24`），`check` 通过且 0 条提示，`gen` 生成 22 个 impl 骨架；Keil V5.39 复测 0 error / 44 warning，Code 58402 B 不变。

## [x] T17 `.ioc` 引脚同步与漂移检测

**文件**：`efw_studio/studio/importer.py`、`checker.py`、`errors.py`、`cli.py`、`tests/studio/test_import.py`

**内容**：

1. 新增 `efw import --sync`：按现有 `.ioc` 刷新引脚与外设，不重建工程、不改其它组件参数
2. 引脚**按物理引脚匹配**：同一 `port`/`pin` 已声明即视为一致（标签改名不影响绑定）；同 id 未匹配则改 `port`/`pin`；否则新增并去重 id
3. 外设按类型补齐；类型变化提示 `HARDWARE_DRIFT`，缺失给 `HARDWARE_UNMAPPED`
4. 容量只升不降；`changes` 为空时不写盘（幂等）
5. 新增 `HARDWARE_DRIFT` 提示层错误码：`check` 比对快照与 `.ioc`，不一致提示运行 `--sync`，不阻断；无 `.ioc` 不比对

**验证**：114 个用例通过；`mishiduobao_f103` 副本 `check` 0 条提示、`import --sync` 报“无变更”，无假漂移。

## T18 资源互斥校验

- [x] catalog 的 `resources` 从占位改为声明式：`{kind, from}`
- [x] `hal.uart/i2c/spi/adc` 声明自身 `bus_id`；`hal.timer` 与 `hal.pwm` 共用 `timer` 品类；`hal.gpio` 声明 `pin`（`port` + `pin`）
- [x] `check` 汇总实例声明，重复时报 `RESOURCE_CONFLICT`（语义层，阻断），`path` 指向后一个实例的 `params`
- [x] 不同品类共用同一编号不冲突（`uart:3` + `i2c:3`）

**验证**：4 条新用例（同 UART、TIM/PWM 共用、同引脚、跨品类不冲突）；全套 118 个用例通过。

## 依赖顺序

```
T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8 → T9
```

T5 可在 T4 后并行编写用例，但实现顺序不变。
