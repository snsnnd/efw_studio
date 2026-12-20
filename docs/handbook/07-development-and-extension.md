# 07 开发、扩展与验证

[返回文档库](../README.md) · [上一章：交互工作流](06-cli-and-visual-workflows.md) · [下一章：审查与路线](08-review-and-roadmap.md)

## 1. 先确定改动属于哪一种事实

| 想新增的能力 | 首先修改 | 不应先做 |
| --- | --- | --- |
| 算法、设备或运行时 API | `efw/include/efw/`、对应 `efw/src/` 层与 C 测试 | 只在 UI 里增加节点名称 |
| 已有函数的工程复用组件 | 工程源码、`.efw/components/` 描述和绑定 | 复制 Runtime 或扩展一个任意代码执行插件 |
| 新的蓝图执行语义 | 描述符/Schema、Provider、resolve/schedule/codegen | 只加一个 Schema enum 就宣称可运行 |
| 新目标/构建链 | TargetProfile、完整 Backend 组合、Provider 和板端 port | 在 CLI/UI/Service 各写一个 `if stm32...` |
| 新业务操作 | 公共业务模块、协议源、Service 适配 | 把业务直接塞进 Electron IPC handler |
| 新交互方式 | UI API、现有会话所有者和组件 | 再造一份模型、保存队列或完整编译检查器 |
| 新验收证据 | 对应分层测试、工具版本和输入/制品身份 | 用旧 checklist 已勾选代替实际运行 |

## 2. 路径一：为工程写一个 custom driver

1. 在 `src/`、`board/` 或已导入的源码根写 C 实现，使用明确的类型、上下文和错误返回。
2. 简单需求直接绑定 `sensor.custom`、`processor.custom`、`actuator.custom`；不必为了每个函数新建一个公共组件类型。
3. 需要复用契约时，创建工程 adapter/preset 描述符，使用新 ID。
4. `project_c` 声明 `execution.kind`、`abi=efw.binding.v1`、sources/headers、entrypoints 及参数来源；允许路径受当前实现限制，不等于任意导入源码根都能直接用于 project_c。
5. 用 `component check` 区分契约可接受与实现就绪，再保存描述符。
6. 实例化到 Module，补齐端口、绑定和调度关系，执行完整 check 和生成预览。
7. 编译并运行对应 Host/目标测试，检查数据、错误和停止行为。

函数骨架生成只是辅助，不替代实现和编译；新文件仍要核对标准类型头文件、context 类型声明和外部工程是否已将其加入构建组。

## 3. 路径二：接入新的核心算法组件

以现有 PID、moving average 为模板，但不要仅复制 JSON：

1. 确认 C 算法 API 已实现，定义输入/输出类型、状态、初始化、时间步长、参数范围和错误语义。
2. 在 `component_registry/algorithms/` 定义端口、属性、中文说明与受信任实现 ID。
3. 在 `compiler/algorithms.py` 接入固定 ABI，检查端口映射及 required inputs。
4. Provider 能正确选择实现，resolve 校验绑定/属性，schedule 明确执行操作和周期。
5. codegen 为每实例建立正确状态、初始化和执行调用；不在 Python/TS 重写算法数学实现。
6. 在 `efw/capabilities.json` 建立能力映射，从 deferred 转入 exposed/partial 时明确范围。
7. 补 registry/ABI/resolve/plan/codegen 测试，再加生成 C 的编译与数值行为回归。
8. 检查 UI 从组件目录获得完整组件和分类；不要另加硬编码 palette 子集。

只有描述、资源检查而没有执行 Provider 的类型，应显示其限制；不能为了“组件数更多”提前宣传原生可运行。

## 4. 路径三：接入新目标平台

1. 定义 profile 的目标能力、合法 backend 与操作集合。
2. 实现/选择 toolchain、build、resource、flash、debug Providers，并注册完整 TargetBackend。
3. BuildPlan 声明命令参数与制品身份，不能靠后续调用方猜路径。
4. 区分 Studio 管理生成物的工程和外部工程，不无条件跳过指纹门禁。
5. 明确 CubeMX/SDK/BSP 所有权；板端实现 platform ops、外设适配、安全输出与时钟。
6. 分开设计检查、生成、构建、导出、烧录和调试，未实现操作返回明确 unsupported/deferred。
7. 硬件执行有独立授权和原因，计划/预检不偷偷刷机。
8. 补工具缺失、资源不匹配、错误制品、未授权、manifest 不匹配等拒绝测试，再做真实板卡验证。

目前是仓库内 Python 注册，不应宣称已经存在完整的第三方插件安装/版本分发体系。对外部工程的 export 也必须声明完整依赖文件，不能直接复用现有固定目录包并认为支持完成。

## 5. 路径四：扩展协议和前端

修改 `efw_studio/protocol.py`，接入公共业务函数及 Service 分发，然后生成协议文件：

```bash
uv run python tools/gen_protocol.py
uv run python tools/gen_protocol.py --check
```

前端在 `ui/api/` 增加适配，经统一 `studioApi/rpc` 访问；把状态交给对应会话所有者，并补旧响应、工程切换、冲突和重复操作测试。

不要手工改 `protocol.json` 来“修白名单”，不要让 UI 自己计算另一套生成指纹，也不要让 Node 主进程重复 Python 的图语义。

Schema 改动使用：

```bash
uv run python tools/gen_types.py
uv run python tools/gen_types.py --check
```

它生成五组 TS/Python 类型，但不实现语义，也不证明 Provider 已支持新字段。生成文件过期时修源和生成流程，不手改两份类型凑一致。

## 6. 验证分成六档

| 档位 | 主要证明 | 典型入口 | 不能证明 |
| --- | --- | --- | --- |
| A 契约静态一致性 | 协议、Schema 类型、TS 类型和能力映射同步 | gen tools、typecheck、capability audit | 交互或硬件行为 |
| B Python/前端逻辑 | 解析、调度、保存、会话、冲突、错误传播 | unittest、Node 逻辑测试 | 真实浏览器全旅程 |
| C Host 真实执行 | 生成 C 能链接 Runtime 且行为正确 | runtime tests、EFW CTest、CLI 临时示例 | MCU 时序与驱动 |
| D 浏览器/桌面 | 用户能操作实际功能，桥接和 UI 状态正确 | Playwright、Electron 实测 | 真板烧录和实时性 |
| E 目标编译与制品 | 目标工具链能生成固件，制品身份和资源满足规则 | Keil/ARM GNU、release/RAM audit | 固件在硬件正确执行 |
| F HIL/长时 | 当前镜像在指定硬件上的功能、时序及恢复 | SWD、UART、外设观测与 soak | 未测板卡/变体同样成立 |

### 常用无硬件入口

```bash
uv run python tools/gen_protocol.py --check
uv run python tools/gen_types.py --check
npm run typecheck
uv run python -m unittest discover -s tests -p 'test_*.py'
npm run test:ui-logic
npm run test:bridge
```

后端测试并非纯静态：部分会编译/运行 Host C、写临时工程或使用工具链；工具缺失时跳过必须记录。UI 全套另需 Playwright/浏览器，Electron 需要单独验证。

EFW CTest 的配置/构建入口见 [02](02-runtime.md)。调试构建需要单独启用 `EFW_ENABLE_DEBUG_BUILD`，不能以默认配置的测试通过证明调试功能开启后一定工作。

### Golden 门禁

```bash
uv run python tools/gate.py
```

门禁在临时副本生成并比较三个样例，同时检查部分 Python 套件及生成一致性。当前 golden/样例存在未提交修改时会主动拒绝；应先审查变更，由用户决定如何纳入版本，不得替用户还原或提交草稿。

`--update` 会改写期望产物，必须是有意接受语义变更并人工审查；不是为了让失败消失而自动运行。`--skip-tests` 只降低覆盖，不代表完整验收。

**现有 `npm run test:all` 也不等于全仓门禁**：未整合全部 Python、C Runtime、目标与硬件测试。不要在报告里把单一脚本通过扩大解释为全仓通过。

## 7. 每次完成应留下什么证据

至少记录：

- 源码提交与是否包含工作区修改。
- 实际命令、工作目录、操作系统/路径形态、工具版本。
- 测试通过、失败、跳过及阻塞数量。
- 生成输入指纹、运行/构建产物身份；有 hardware 时记录镜像 SHA-256。
- 没有验证的边界，尤其 UI、外部 Keil、真实硬件和实时性。

测试“返回了 OK”之外，还要断言关键效果：生成 C 数值正确；失败后文件确实恢复；布局确实保留；导出解包后确实能重建；UART 命令确实产生期待响应；watchdog 确实复位且原因正确。

新文档放在当前指南或知识库；历史报告保留原日期，改现状不要回写历史结论。避免继续增加与源码重复的手写能力清单。
