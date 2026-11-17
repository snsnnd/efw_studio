# M5 阶段一验收清单

- [x] `service.capabilities` 返回 api_version 2 与 6 个 v2 方法；Service dispatch 与 Electron `METHODS` 一致。
- [x] `project.open` 返回 `model_version/mode`；v1=legacy，v2=v2，未知版本=unsupported。
- [x] v1 工程调用 `blueprint.check` / `generate.v2.*` 返回 `NEEDS_MIGRATION`，不写盘、不隐式迁移。
- [x] 迁移面板支持 context/accessor/defines；预览显示 blocker/token；提交成功后重新载入为 v2 并展示 backup。
- [x] `component_binding_demo` 副本在 UI 中填写 `SensorContext`/`src/components.h` 后完成迁移并进入 v2 计划。
- [x] v2 `blueprint.check` 返回 resolved、任务顺序、计数与诊断；不调用 legacy `project.analyze`。
- [x] v2 生成预览零写盘、失败零文件零 token；提交校验 token 与 operation-id，成功后刷新 generated/。
- [x] 提交失败注入会恢复旧 `generated/` 字节并删除新建文件；锁在 finally 释放；重复 operation-id 返回历史结果。
- [x] v2 检查失败只显示诊断；e2e 确认没有调用 legacy analyze / generate.preview / generate.commit。
- [x] `npm run typecheck`、tests/studio（144）、tests/compiler（含 v2 generate）、tests/bridge（9）、tests/ui-v2（3）全部通过。
- [x] `tools\gate.py` 全部 PASS；legacy golden 未漂移。
- [x] 保留 `efw_studio/service.py`、`desktop/main.mjs`、`tools/bridge.mjs` 中用户已有 Windows 启动/传输改动，仅追加新方法。
- [x] 未修改 `examples/zhixianxunji/**`、`efw/**` 与用户未提交文件内容。
