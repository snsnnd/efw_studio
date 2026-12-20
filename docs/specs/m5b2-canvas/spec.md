# M5-b2 规格收口记录：v2 画布

日期：2026-11-19

本文件记录当前 v2 画布、布局持久化和连线校验实现。

## 1. 当前范围

- `blueprint.connection.check` 使用编译器规则校验候选连线。
- `CanvasViewModel` 从 `model + resolved + layout + diagnostics` 构造画布视图。
- v2 画布支持节点、端口、连线、层级进入、平移、缩放、节点拖动和检查器。
- 节点位置和模块视图通过 `blueprint.save` 保存。
- 节点新增/删除和状态机编辑不在本阶段。

## 2. 连线校验

请求使用扁平字段：

```ts
{
  path,
  from_node,
  from_port,
  to_node,
  to_port,
  channel?,
  model?,
  id?
}
```

服务读取磁盘模型或传入的 v2 草稿，分别检查基线和候选模型，只返回新增诊断。`ok` 仅在新增诊断没有 error 时为 true。返回的 link 只有在 `ok` 后才能写入草稿并保存。

## 3. 画布数据来源

- 节点范围由当前 graph 层决定。
- 端口只来自 `resolved`；resolved 不可用时可以显示无端口的模型节点，但不得猜造端口。
- 坐标优先使用 `layout.nodes`，缺失时采用稳定自动布局。
- 模块视图使用 `layout.views[graphId]`。
- 诊断按 `node_id` 与 `link_id` 计数。

## 4. 交互保存

- 节点拖动只先更新本地布局，结束后调用 `blueprint.save`。
- 模块视图操作停止后保存视图变换。
- 连线创建先调用 `blueprint.connection.check`，失败只提示诊断，不写盘。
- 属性、绑定和连线删除统一通过 `blueprint.save`。
- 同一时间只允许一个保存操作；失败保留本地草稿。

## 5. 页面接入

v2 工程打开后进入 v2 蓝图画布。计划、检查、生成预览、生成提交和诊断保留在同一页面；画布不复制编译器语义规则。

## 6. 验证状态

连线校验、resolved 端口、层级画布、布局坐标、非法连线零写入、合法连线落盘、绑定编辑和页面门禁均已有 Host/浏览器测试。后续进入前端体验优化；目标侧运行验证需要硬件。
