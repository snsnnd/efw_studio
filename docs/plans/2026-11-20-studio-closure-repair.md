# EFW Studio 跨层闭环修复计划

- 日期：2026-11-20
- 范围：`efw`、`efw_studio` Service/compiler、`studio-cli`、React/Electron Studio
- 目标：把当前“建模→检查→生成→Host 构建”的中间闭环，收敛为可从零创建、验证、构建、运行和交付的统一产品闭环。

## 当前基线

已具备：

- EFW Runtime 生命周期、模块、调度、IO、设备、算法与 Host CTest；
- v2 schema、registry、resolve、schedule、codegen；
- RPC 项目 CRUD、revision、蓝图保存、生成 preview/commit、Host build；
- UI v2 画布、组件树、属性/绑定、诊断跳转、冲突保护。

未闭合：

- CLI 只有 `check` 与只读 `generate`；
- 没有统一 `init/doctor/build/run/export/operation` 命令；
- Host 生成输入指纹和 generated artifact 校验不完整；
- Windows/MSVC 生成 CMake 与 EFW 构建契约不一致；
- STM32 只能导入、生成和体检，不能由 Studio 最终构建；
- UI 缺少示例引导、真实生成 diff、运行/导出入口；
- 文档与当前实现存在历史版本混杂。

## 阶段计划

### Phase 1：生成与构建可信度（已完成本轮首批）

1. 修复 registry hash 字段漂移，保证 descriptor 变化使 fingerprint 变化；
2. 将 EFW Runtime 源码摘要写入 `ProjectSnapshot`；
3. 让 `build.run` 与 `build.doctor` 共用 generated artifact 摘要校验；
4. 调整 build preflight 顺序，优先报告缺失工具链；
5. 修复生成 Host CMake 的 MSVC C11 atomic 选项和 Unix `m` 链接；
6. 增加对应的回归测试。

验收：

- descriptor、EFW Runtime、generated 文件任何变化都不能被误判为 fresh；
- 缺少 CMake 返回 `TOOLING`；
- MSVC 生成 CMake 不链接 `m`，并启用 `/utf-8`、`/experimental:c11atomics`；
- 既有 compiler、Service 和 EFW 测试保持通过。

### Phase 2：统一 CLI 产品面

1. 复用 Service/Compiler DTO，扩展 CLI：
   - `init`
   - `check`
   - `generate --preview`
   - `generate --commit`
   - `doctor`
   - `build`
   - `run`
   - `export`
   - `operation`
2. 增加可安装的 `efw` console entry；
3. 为 `init` 增加 `host-minimal`、`host-sensor` 模板；
4. 为 build/run 提供结构化日志、退出码、超时和取消；
5. 增加 operation 状态查询和幂等重放。

验收：

```text
efw init --template host-minimal
→ efw check
→ efw generate --preview
→ efw generate --commit
→ efw doctor
→ efw build
→ efw run
→ efw export
```

### Phase 3：Studio 用户旅程

1. Welcome 增加示例项目选择器和模板说明；
2. 新建项目直接生成最小可检查/可构建模板；
3. 组件树提供“创建 module→task→绑定→连线”的首条路径引导；
4. 将“生成 generated/”改为真正执行生成或改名为“打开生成工具”；
5. 增加生成代码内容 diff；
6. 统一 `BindingEditor` 与 `TextDocuments` 的源码写入 owner；
7. 持久化根画布视口；
8. 增加构建取消；
9. 将 resolve issues 纳入问题面板。

### Phase 4：平台交付边界

1. 明确 Host、STM32/Keil 的能力矩阵；
2. STM32 项目中隐藏或标记不可用的 native 组件；
3. 增加 generated 接入 Keil 的检查与可操作说明；
4. 设计 `export keil` / `export host` 交付包；
5. 有真实工具链时增加 Windows/MSVC、Keil 和 HIL 验证。

### Phase 5：文档与质量门禁

1. 更新 `docs/ARCHITECTURE.md` 的过时范围描述；
2. 增加当前 CLI/RPC/UI 能力真值表；
3. 将跨层闭环加入 gate：
   - fingerprint freshness；
   - generated artifact integrity；
   - generated CMake on GCC/MSVC；
   - CLI end-to-end；
   - UI first-success path；
4. 保留 EFW CTest、compiler、Service、bridge、UI 分层测试。

## 本轮执行顺序

本轮先完成 Phase 1，原因是它直接影响生成物可信度和构建安全；随后进入 Phase 2 的 CLI 最小闭环。UI 和 STM32 交付在后续阶段实施，避免在底层输入/构建契约未稳定前扩展交互。
