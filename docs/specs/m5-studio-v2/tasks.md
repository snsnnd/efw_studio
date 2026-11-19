# M5 任务清单

> 2026-11-19 更新：迁移功能、v1 模式与迁移面板已删除；本清单仅保留历史记录。

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m5-studio-v2/spec.md)

## T1 Studio v2 适配层
- [x] 新建 `efw_studio/studio/v2.py`：`capabilities`、`migrate_preview`、`migrate_commit`、`blueprint_check`。
- [x] 复用 M4 `plan_migration/apply_migration` 与 `load_snapshot/check_project`；v1 调用 v2-only 方法返回 `NEEDS_MIGRATION`。
- [x] `efw_studio/project.py::open_project` 返回 `model_version` 与 `mode`（legacy/v2/unsupported）。
- [x] 验证：`tests/studio/test_v2_service.py` 覆盖 capabilities、v1 拒绝、v2 check、迁移参数与错误码。

## T2 v2 生成事务
- [x] 新建 `efw_studio/studio/v2_generate.py`：preview 使用 `compile_project`，token=input_fingerprint，零写盘。
- [x] commit 校验 token/工程版本/artifact 路径，tempfile+replace 写入，失败恢复旧字节并删除新建文件。
- [x] 实现 `.efw/generate.lock`、`.efw/generations/<operation-id>.json`、重复 token/ID 幂等与冲突。
- [x] 验证：`tests/compiler/test_v2_generate.py` 覆盖成功、错误 token、冲突、锁、注入失败回滚、路径穿越。

## T3 RPC 接线
- [x] `efw_studio/service.py` dispatch 表追加 `service.capabilities`、`project.migrate.preview/commit`、`blueprint.check`、`generate.v2.preview/commit`。
- [x] `desktop/main.mjs` 的 `METHODS` 追加同名方法；保留用户现有 Windows 启动改动。
- [x] ServiceError 映射：`NEEDS_MIGRATION`、`CONFLICT`、`BAD_PARAMS`、`NOT_FOUND`，不把预期失败包成 INTERNAL。
- [x] 验证：`tests/bridge.test.mjs` 或新服务测试确认白名单与 dispatch 一致；未知方法仍拒绝。

## T4 UI 模式门禁与迁移面板
- [x] `ui/types.ts`/`ui/rpc.ts` 增加 v2 DTO 与调用封装。
- [x] `Editor` 按 `project.mode` 分支；v2 不调用 `project.analyze` 与 legacy 生成，失败只显示诊断。
- [x] 新建 `MigrationPanel`：context/accessor/defines 输入、预览 blocker/token、显式提交、backup 展示、成功后重载。
- [x] 验证：`tests/ui-v2.test.mjs` 覆盖 v1 迁移入口、提交后进入 v2、blocker 时不能提交。

## T5 v2 计划与生成面板
- [x] 新建 `V2PlanPanel`：调用 `blueprint.check`，展示任务顺序、节点/槽位/话题计数与诊断。
- [x] 生成预览展示文件与 sha256；提交要求 token + operation-id，成功后刷新 generated/。
- [x] v2 模式隐藏/禁用 legacy 画布保存与生成入口；源码编辑器保持可用。
- [x] 验证：`tests/ui-v2.test.mjs` 覆盖 plan 展示、预览/提交、v2 失败不触发 legacy。

## T6 文档与回归
- [x] 更新 `docs/ARCHITECTURE.md` 与 `docs/designs/blueprint-v2.md` 的 M5 状态、RPC 表与阶段边界。
- [x] `npm run typecheck`、`tests/studio`、`tests/compiler`、`tests/bridge`、`tests/ui-v2` 全部通过。
- [x] 手工验证：迁移 `component_binding_demo` 副本后 UI 进入 v2 模式；v1 工程仍走 legacy 且显示迁移入口。

## T7 全量门禁与提交
- [x] 运行 `tools\gate.py`，确认 studio/legacy/compiler/runtime/gen-types/catalog/golden 全部 PASS。
- [x] 只暂存本规格列出的文件；保留 `efw_studio/service.py`、`desktop/main.mjs`、`tools/bridge.mjs` 中用户已有改动并在其上追加。
- [x] 提交信息建议：`feat(studio): version-gated v2 check, migration and generation`。
