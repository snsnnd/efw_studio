# M5-b1 任务清单

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m5b1-save-layout/spec.md)

## T1 布局 schema 与读取
- [x] 新建 `schemas/layout.schema.json`（version/nodes/views，闭合字段与坐标范围）。
- [x] `tools/gen_types.py` 增加 layout 目标，生成 `ui/generated/layout.ts` 与 `efw_studio/generated/layout.py`。
- [x] 新建 `efw_studio/studio/layout.py`：读取/校验、空布局、`layout_error`、`layout_warnings`。
- [x] 验证：`tests/studio/test_layout.py` 覆盖缺失、损坏、过期节点、非法坐标、正常读写。

## T2 事务引擎
- [x] 新建 `efw_studio/studio/transaction.py`：operation 记录、请求摘要、状态机、journal。
- [x] 实现 `.efw/write.lock` 排他创建与释放；同 ID 重放/冲突。
- [x] 实现 revision 双校验、tempfile+replace 写入、失败恢复、prepared/committing 恢复。
- [x] 验证：`tests/studio/test_transaction.py` 覆盖成功、revision 冲突、重放、journal 回滚、锁冲突、blocked。

## T3 blueprint.save RPC
- [x] `efw_studio/studio/v2.py` 增加 `blueprint_save`，映射到事务引擎。
- [x] `efw_studio/service.py` 与 `desktop/main.mjs` 追加 `blueprint.save`（保留用户现有改动）。
- [x] 保存后调用 v2 check；失败返回 `analysis:null/analysis_error`，不回滚文件。
- [x] 验证：`tests/studio/test_blueprint_save.py` 覆盖成功、未知字段保留、双 revision 冲突、分析失败不回滚。

## T4 open 布局契约
- [x] `project.open` v2 增加 `layout/layout_revision/layout_error/layout_warnings/capabilities`。
- [x] v1 返回空布局与空 revision，legacy 行为不变。
- [x] 验证：`tests/studio/test_v2_service.py` 增加 layout 字段断言。

## T5 UI 布局读取
- [x] `ui/types.ts` 增加布局 DTO；`V2PlanPanel` 展示 `layout_error/layout_warnings`。
- [x] 不改变画布拖拽与保存路径；B1 不调用 `blueprint.save`。
- [x] 验证：`npm run typecheck`；`tests/ui-v2.test.mjs` 断言损坏布局警告可见。

## T6 文档、门禁与提交
- [ ] 更新 `docs/ARCHITECTURE.md`（blueprint.save、layout、错误码）与 `docs/designs/blueprint-v2.md` 的 B1 状态。
- [ ] 运行 `npm run typecheck`、`tools/gen_types.py --check`、`tests/studio`、`tests/compiler`、`tests/bridge`、`tests/ui-v2`、`tools\gate.py`。
- [ ] 只暂存本规格列出的文件；保留 `service.py`、`desktop/main.mjs` 中用户已有改动。
- [ ] 提交信息建议：`feat(studio): layout contract and blueprint save transaction`。
