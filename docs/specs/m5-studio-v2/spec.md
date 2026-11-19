# M5 规格：Studio v2 接入（阶段一）

日期：2026-11-17
> 2026-11-19 更新：迁移功能、v1 模式与迁移面板已删除，Studio 只接受蓝图 v2。本文件保留为历史设计记录。

范围：`efw_studio/studio`、`efw_studio/service.py`、`efw_studio/server.py`、`desktop/main.mjs`、`ui/**`、测试与文档。
不包含：v2 画布编辑/蓝图保存事务、旧路径删除、打包默认示例全局切换、构建/烧录（M6/M7）。

## 1. 现状证据

- [service.py](file:///d:/efw_studio/efw_studio/service.py#L27-L48) 的方法白名单只有 legacy 的 `project.open/analyze`、`generate.preview/commit`、`build.run`，没有 v2 `check` 或迁移方法。
- [main.mjs](file:///d:/efw_studio/desktop/main.mjs#L14-L18) 的 Electron 白名单与 Service 表一一对应；新增 RPC 必须同时追加，否则桌面端直接拒绝。
- [Editor.tsx](file:///d:/efw_studio/ui/pages/Editor.tsx#L278-L299) 的生成始终调用 legacy `generate.preview/commit`；画布和 `project.analyze` 按 v1 模型工作。
- [project.open_project](file:///d:/efw_studio/efw_studio/project.py#L446-L477) 不校验版本，可打开 v2 文件；但它返回的是 legacy 函数卡，不能作为 v2 语义来源。
- M4 已提供可复用的 `plan_migration` / `apply_migration`，包含 token、备份、回滚与 operation-id 幂等；M5 只做 Studio 适配，不复制迁移逻辑。
- v2 `check_project` 与 `compile_project` 已返回闭合诊断、`input_fingerprint`、plan 与 artifacts；v2 生成尚未有写盘 RPC。

## 2. 目标

1. Service 暴露迁移 `preview/commit`、v2 `blueprint.check`、v2 生成 `preview/commit`，CLI 已有能力保持一致。
2. Studio 按 `efw.json` 版本进入 `legacy` 或 `v2` 模式；v2 失败只显示诊断，**绝不回退调用 legacy**。
3. v1 项目显示迁移面板：预览 blocker/警告/token，显式提交后重新打开为 v2。
4. v2 项目显示只读执行计划（节点/任务/槽位/话题/诊断），生成走“预览 → 显式提交”，提交前可查看文件与摘要。
5. 迁移与生成提交都具备幂等 operation-id、锁与失败回滚，沿用 M4 的数据安全标准。

## 3. 决策

**D1 版本模式**
`project.open` 返回值增加 `model_version`（`1/2/其他`）与 `mode`（`legacy/v2/unsupported`）。以磁盘 `efw.json` 的 `version` 为准，不由 UI 或文件内容猜测。`unsupported` 只返回诊断，不进入任何生成路径。

**D2 RPC 方法**
```text
service.capabilities {} -> {api_version:2, methods, project_versions:[1,2], migration:true, v2_generate:true}

project.migrate.preview {path, context?, defines?}
  -> MigrationReport.as_dict() + {model_version}

project.migrate.commit {path, token, operation_id, context?, defines?}
  -> ApplyReport.as_dict()

blueprint.check {path}
  -> {api_version:2, model_version:2, ok, input_fingerprint, semantic_hash,
      diagnostics, resolved:{nodes,bindings,contexts,records,slots,topics,tasks},
      plan:{task_order,tasks}}

generate.v2.preview {path}
  -> {ok, token, input_fingerprint, files:[{name,sha256,content}], diagnostics}

generate.v2.commit {path, token, operation_id}
  -> {ok, files:[{name,sha256}], generated:[...], diagnostics}
```
`context` 为 `{c_type, header, accessor?}`；`defines` 为对象 `{NAME: VALUE}`。v2-only 方法在 v1 工程上返回 `NEEDS_MIGRATION`，不隐式迁移。

**D3 迁移适配**
`project.migrate.preview/commit` 直接调用 M4 `plan_migration/apply_migration`，参数一一映射；不新增迁移规则。commit 成功后同一次响应返回 `backup` 与 `files`，UI 重新 `project.open` 进入 v2 模式。blocker 存在时 commit 必须由后端拒绝，UI 不以禁用按钮代替服务端校验。

**D4 v2 检查**
`blueprint.check` 只接受 v2 工程：`load_snapshot` + `check_project`；成功或失败都返回诊断与 `input_fingerprint`，失败时 `resolved` 为 `null`。不运行 legacy `project.analyze`，不写索引缓存以外的文件。

**D5 v2 生成预览**
`generate.v2.preview` 使用 `compile_project(load_snapshot(path))`；失败返回 `ok:false`、空 `files/token` 与完整诊断。成功 token 固定为 `input_fingerprint`，文件内容只用于 UI 差异展示，不落盘。

**D6 v2 生成提交**
- 重新编译并要求 `token == 当前 input_fingerprint`；只接受 `generated/` 下的 artifact 名，拒绝绝对路径/`..`。
- 提交前记录受影响文件的旧字节；逐个 tempfile+`os.replace` 写入；任一步失败恢复旧文件并删除本次新建文件。
- 完成记录 `.efw/generations/<operation-id>.json`；相同 token/operation-id 返回历史结果，不重复写；不同输入同 ID 返回 `CONFLICT`。
- `.efw/generate.lock` 使用 `O_CREAT|O_EXCL`，finally 释放；不删除不在 artifact 列表中的文件（例如 legacy `generated/main.c`）。
- 不构建、不烧录、不修改 `efw.json`、`layout.json`、源码或用户 main。

**D7 UI 模式门禁**
`Editor` 以 `project.mode` 分支：
- `legacy`：保留现有画布、`project.analyze`、legacy 生成；新增“迁移到 v2”入口。
- `v2`：不调用 `project.analyze`、不调用 legacy `generate.preview/commit`；显示只读 v2 计划与 v2 生成面板，源码编辑器仍可用。
- `unsupported`：只显示诊断与文件树，禁用画布和生成。
任何 v2 RPC 失败只渲染 `diagnostics`；不得捕获后改调 legacy。

**D8 迁移面板**
- 可选输入：context 类型/头文件/accessor、宏键值对。
- 预览显示 `components/links/types` 变化、blocker/warning、token；blocker 存在时提交按钮禁用且服务端仍会拒绝。
- 提交使用客户端 `crypto.randomUUID()` 生成 operation-id；显示 backup 路径；成功后 `project.open` 重载。
- 不自动修复样本，不自动传入猜测的 context/accessor。

**D9 v2 面板**
- 打开或刷新时调用 `blueprint.check`；展示任务顺序、节点/槽位/话题计数与诊断，节点按稳定 ID 排列。
- “生成预览”展示文件列表与 sha256；“提交生成”需要 token 与 operation-id，成功后刷新 `generated/`。
- 运行值、烧录和构建不在本阶段。

**D10 接入边界**
允许在现有未提交修改之上**追加**方法：`service.py` 的 dispatch 表、`desktop/main.mjs` 的 `METHODS`、`tools/bridge.mjs` 不改传输逻辑。保留用户已有的 Windows 启动/隐藏窗口改动，不重排、不回退。新增逻辑集中在 `efw_studio/studio/v2.py` 与 `efw_studio/studio/v2_generate.py`，Service 只做参数映射与错误转换。

**D11 阶段边界**
本规格完成后，v2 项目可在 Studio 中检查、生成与迁移，但**不切换打包默认示例、不删除 legacy 路径**，v2 画布仍只读。完整画布编辑、`blueprint.save` 事务、默认入口全局切换与 legacy 删除列为 M5-b，避免在画布契约未迁移时出现“后端硬切、界面不可用”。

## 4. 文件级改动

| 文件 | 改动 |
|---|---|
| `efw_studio/studio/v2.py`（新建） | capabilities、migrate preview/commit、blueprint.check、参数与错误映射 |
| `efw_studio/studio/v2_generate.py`（新建） | v2 preview/commit、token、锁、备份/回滚、operation 记录 |
| `efw_studio/service.py` | dispatch 表追加 5 个方法（保留现有改动） |
| `efw_studio/project.py` | `open_project` 返回 `model_version/mode` |
| `desktop/main.mjs` | `METHODS` 追加同名方法（保留现有改动） |
| `ui/types.ts`、`ui/rpc.ts` | v2 RPC 与 DTO 类型 |
| `ui/pages/Editor.tsx` | 按 `mode` 分支；v2 不调用 legacy analyze/generate |
| `ui/components/MigrationPanel.tsx`（新建） | 迁移预览/提交表单与诊断 |
| `ui/components/V2PlanPanel.tsx`（新建） | 只读 plan、v2 生成预览/提交 |
| `tests/studio/test_v2_service.py`（新建） | RPC 正反例、幂等、无回退 |
| `tests/compiler/test_v2_generate.py`（新建） | token/锁/回滚/幂等、artifact 路径安全 |
| `tests/ui-v2.test.mjs`（新建） | 版本门禁与迁移/生成主链路 |
| `docs/ARCHITECTURE.md`、`docs/designs/blueprint-v2.md` | M5 阶段状态与 RPC 说明 |

## 5. 验证标准

1. `service.capabilities` 列出新方法；Electron 白名单与 Service 表一致，未知方法仍拒绝。
2. v1 工程 `blueprint.check` / `generate.v2.preview` 返回 `NEEDS_MIGRATION`，无写盘、无 legacy 调用。
3. 迁移面板：预览 blocker 时不能提交；合法 token + operation-id 提交成功，备份存在，重开为 v2；重复提交返回 `already-applied`。
4. v2 `blueprint.check` 返回 resolved 与稳定诊断；不调用 `project.analyze`。
5. v2 生成预览失败零文件零 token；成功 token 可提交；错误 token/冲突 operation-id 不写盘；写入注入失败后旧 `generated/` 字节完全恢复。
6. UI e2e：v1 项目显示迁移入口；迁移后进入 v2 模式并显示 plan；v2 模式生成预览/提交成功；人为让 v2 check 失败时不出现 legacy 生成调用。
7. `npm run typecheck`、`python -m unittest discover -s tests/compiler -t .`、`tests/studio`、`tests/bridge`、`tests/ui-v2` 全部通过；`tools\gate.py` 保持 PASS。

## 6. 非目标

- 不做 v2 画布编辑、`blueprint.save`、布局草稿与 revision 冲突。
- 不删除 legacy 生成/读取路径，不切换打包默认示例。
- 不实现构建、烧录、在线参数或 HIL。
- 不修改 `examples/zhixianxunji/**`、`efw/**` 与用户未提交文件内容（只允许 D10 的追加）。
