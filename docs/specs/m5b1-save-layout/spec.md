# M5-b1 规格收口记录：布局与蓝图保存

日期：2026-11-19

本文件记录当前 v2 布局和保存契约。

## 1. 布局契约

`layout.json` 使用闭合结构：

```json
{
  "version": 1,
  "nodes": { "sensor": { "x": 200, "y": 120, "collapsed": false } },
  "views": { "sensing": { "tx": 40, "ty": 20, "scale": 1 } }
}
```

缺失布局等价于空布局；损坏 JSON 或非法顶层版本返回 `layout_error`，保留磁盘字节；过期节点、非法字段和非 finite 坐标只产生 `layout_warnings`。布局不参与语义检查和生成指纹。

## 2. `project.open`

v2 打开结果包含：

- `layout`
- `layout_revision`
- `layout_error`
- `layout_warnings`
- `capabilities.layout`
- `capabilities.blueprint_save`

工程模型和布局都只按当前 v2 契约读取。

## 3. `blueprint.save`

请求包含：

```ts
{
  path,
  operation_id,
  model,
  layout?,
  revisions: { model, layout? }
}
```

模型 revision 必填；请求写布局时布局 revision 也必填。任一 revision 不匹配时零写入并返回 `CONFLICT`。保存未知模型字段原样保留，不执行生成或构建。

## 4. 事务语义

- operation 记录位于 `.efw/operations/<id>.json`。
- `.efw/write.lock` 使用排他创建；锁冲突返回 `TRANSACTION_PENDING`。
- 每个文件记录 before/after 摘要；使用 tempfile + `os.replace`。
- 中途失败恢复所有原字节；首次创建的布局文件会被删除。
- `prepared/committing` 记录在下一次保存前按 journal 恢复；发现第三方内容时标记为 `blocked`，不覆盖。
- 同 operation id 同参数重放历史结果；同 id 不同参数返回 `CONFLICT`。

## 5. UI 边界

本契约由 v2 画布使用。节点坐标、折叠状态和模块视图写布局文件；模型语义仍写 `efw.json`。保存失败保留本地草稿，保存后的分析错误不撤销文件。

## 6. 验证状态

布局读取、损坏警告、双 revision、幂等、回滚、锁冲突和分析失败测试已纳入 Studio 门禁。后续只补充运行时 Host 语义测试和前端体验优化。
