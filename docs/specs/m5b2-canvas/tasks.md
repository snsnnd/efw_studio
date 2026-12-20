# M5-b2 当前任务清单

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m5b2-canvas/spec.md)

## T1 连线校验

- [x] `blueprint.connection.check` 已接入能力清单、Service dispatch 和桌面白名单。
- [x] 合法候选返回可落盘 link；非法候选返回新增诊断并零写入。
- [x] 草稿模型、通道、端口、fan-in 和层级规则均由编译器检查。

## T2 画布适配层

- [x] `CanvasViewModel` 使用 resolved、模型、布局和诊断。
- [x] 端口只来自 resolved；resolved 缺失时不伪造端口。
- [x] 节点、连线、层级和诊断计数稳定。

## T3 交互画布

- [x] SVG 节点卡、端口、连线、选中态和诊断徽标。
- [x] 双击模块进入子图，面包屑返回。
- [x] 空白拖动平移，滚轮缩放，模块视图可恢复。

## T4 布局和语义保存

- [x] 节点拖动保存布局坐标。
- [x] 连线、属性、绑定编辑先校验再保存。
- [x] 保存串行化，失败保留草稿。

## T5 页面和验证

- [x] v2 计划面板接入画布。
- [x] v2 页面默认进入蓝图画布。
- [x] UI、bridge、Studio、compiler、类型生成和 gate 通过。
- [ ] 优化前端交互反馈、错误呈现和编辑器细节。
