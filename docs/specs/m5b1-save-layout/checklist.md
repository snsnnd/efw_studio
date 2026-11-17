# M5-b1 验收清单

- [x] `layout.json` 有闭合 schema 与生成的 TS/Python 类型；缺失返回空布局与空 revision。
- [x] 损坏布局返回 `layout_error`，过期节点/视图返回 `layout_warnings`，语义 check 仍可继续。
- [x] `blueprint.save` 同时校验 model/layout revision；任一冲突零写入。
- [x] operation_id 重放返回历史 revision；不同参数返回 `CONFLICT`；写锁存在返回 `TRANSACTION_PENDING`。
- [x] journal 记录 before/after 全量摘要；中途写失败恢复旧字节，首次 layout 删除。
- [x] `prepared/committing` 记录在下次写入前恢复；第三方内容标记 `blocked` 且不覆盖。
- [x] 未知 `efw.json` 字段原样保存；保存后分析失败只返回 `analysis_error`，不回滚文件。
- [x] `project.open` v2 返回 layout/revision/error/warnings/capabilities；v1 保持空布局。
- [x] UI v2 计划面板展示损坏布局警告；B1 未改变画布拖拽与保存路径。
- [x] `gen_types --check`、`npm run typecheck`、tests/studio（168）、tests/bridge（9）、tests/ui-v2（3）、`tools\gate.py` 全部通过。
- [x] `file.write` 允许编辑 `layout.json` 并拒绝非法 JSON；generated/ 仍只读。
- [x] 保留 `service.py`、`desktop/main.mjs` 中用户已有改动，仅追加 M5-b1 方法。
