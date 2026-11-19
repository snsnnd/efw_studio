# M5-b2 验收清单

> 2026-11-19 更新：v1 支持与迁移面板已删除；本清单仅保留历史记录。

- [x] `blueprint.connection.check` 在 capabilities/调度表/Electron 白名单中可见。
- [x] 合法连线返回 `ok:true` 与可落盘 link；非法连线返回新增诊断且零写入。
- [x] v1 或非 v2 草稿被 `NEEDS_MIGRATION`/`BAD_PARAMS` 拒绝。
- [x] 画布端口全部来自 resolved；resolved 缺失时不显示伪造端口。
- [x] 拖动节点后 layout 坐标持久化，模型语义摘要不变。
- [x] 模块视图平移/缩放重开后可恢复；主蓝图视图不写 layout。
- [x] 连线只能由 `connection.check` 放行；失败只在画布提示。
- [x] 绑定编辑保存后 `blueprint.check` 可解析，错误可见。
- [x] v2 打开默认进入画布，v1 迁移/legacy 蓝图不受影响。
- [x] typecheck、gen-types --check、studio/compiler/bridge/ui-v2/ui-v2-canvas/gate 全绿。
