# EFW 项目文档库

这套文档帮助你把 EFW 理解成**一个从应用描述到设备执行的系统**，而不是相互独立的核心库、CLI 和可视化产品。

本轮梳理日期：2026-11-23。依据为 `refactor/efw-core-split` 分支当前工作区，基线提交 `00d1508`，**包含当时尚未提交的源码**。它不是已发布版本的兼容性承诺。

## 从哪里开始

| 想解决的问题 | 阅读入口 |
| --- | --- |
| 整个项目如何组成，各部分为什么存在？ | [01 系统心智模型](handbook/01-system-model.md) |
| 不使用 Studio，如何编写和运行 EFW C 应用？ | [02 核心运行时](handbook/02-runtime.md) |
| Host、STM32、工具链、板卡与烧录是什么关系？ | [03 目标平台](handbook/03-target-platform.md) |
| 一个组件如何从描述变成实际执行代码？ | [04 组件与编译链](handbook/04-components-and-compiler.md) |
| 保存、检查、生成、构建分别读写什么？ | [05 服务与工程状态](handbook/05-service-and-project-state.md) |
| 我应当怎样使用 CLI 和可视化完成工程？ | [06 CLI 与可视化工作流](handbook/06-cli-and-visual-workflows.md) |
| 新增组件、目标平台、协议或功能要改哪里？ | [07 开发、扩展与验证](handbook/07-development-and-extension.md) |
| 审查发现什么，下一步优先完善什么？ | [08 审查结论与完善路线](handbook/08-review-and-roadmap.md) |

### 按角色阅读

- **第一次接触项目**：01 → 06 → 04；先在 Host 完成闭环，再考虑真实板卡。
- **嵌入式应用开发**：02 → 03 → 04；先明确谁拥有执行循环、时钟和硬件初始化。
- **组件开发**：04 → 07 → 05；先定义契约，再接入实现、能力审计与生成测试。
- **Studio/交互开发**：05 → 06 → 07；不要在 UI 中复制编译语义。
- **维护者/架构决策**：01 → 08 → 对应系统章节；区分已存在的代码、验证证据与改进建议。

## 现有专题文档

知识库讲系统关系和日常用法；下列文档保留专题细节，不要求重复阅读所有设计稿。

| 主题 | 文档 | 使用注意 |
| --- | --- | --- |
| CLI 命令速查 | [CLI_GUIDE](CLI_GUIDE.md) | 具体参数以 `uv run efw --help` 和子命令帮助为准 |
| 早期总体设计及协议细节 | [ARCHITECTURE](ARCHITECTURE.md) | 跨阶段说明较多，现状优先阅读本知识库和当前代码 |
| 蓝图契约 | [blueprint-v2](designs/blueprint-v2.md)、[PORT_PROTOCOL](PORT_PROTOCOL.md) | 区分契约设计范围与编译器已经支持的子集 |
| C 声明与索引 | [C_PARSER](C_PARSER.md) | 索引不是目标编译器，不承诺精确 ABI 或任意 C 扩展 |
| 核心与手写应用 | [EFW_FOUNDATION](EFW_FOUNDATION.md)、[efw-functional-app](designs/efw-functional-app.md) | 当前 API 以 `efw/include/efw/` 和示例为准 |
| STM32 工程导入 | [STM32_IMPORT](STM32_IMPORT.md) | 通用 Keil 导入和 G431 standalone 后端不是同一种构建链 |
| 命令与遥测 | [EFW_COMMAND](EFW_COMMAND.md)、[EFW_LITETUNE_HOST](EFW_LITETUNE_HOST.md) | 板端协议与 Studio 项目服务协议不同 |
| 长时与硬件验证 | [EFW_LONG_TARGET](EFW_LONG_TARGET.md)、[HIL_TEST_PLAN_WINDOWS](HIL_TEST_PLAN_WINDOWS.md)、[HIL_RESULTS_WINDOWS](HIL_RESULTS_WINDOWS.md) | 历史硬件结果不等于当前工作区镜像已经验证 |

## 文档与事实的优先级

1. **当前实现与可复现实验**回答“现在能做什么”。
2. **Schema、协议源、公开头文件**回答“当前数据/API 契约是什么”。
3. **本知识库和专题指南**回答“怎么理解、怎么使用”。
4. `docs/designs/` 记录设计；`docs/specs/` 记录阶段需求与验收；`docs/plans/` 记录计划；`docs/reports/` 和 `docs/archive/` 记录某一时点的结果或历史。它们不自动成为现行能力承诺。

发生冲突时，不要凭文档勾选项推断功能已实现；先定位实现、相应测试，再更新说明。不要把 `generated/`、生成类型、`protocol.json` 或测试 golden 当作手写事实源。

## 这轮审查的边界

六个方向覆盖一方代码的核心运行时、目标平台、组件/编译链、服务/工程状态、CLI/UI 入口、测试与文档。它是架构与使用审查，不是每个源文件逐行安全审计。

未覆盖第三方 CMSIS/HAL 的逐行审计、对每块板卡重新烧录、所有实时性指标复测和所有可视化交互实测。本轮验证的具体结果和未完成项统一见 [08 审查记录](handbook/08-review-and-roadmap.md)，不能用“存在测试文件”替代“本轮测试通过”。
