# M4 验收清单

- [x] 模型引用的 record 头文件以独立 TU 索引，未被任何 `.c` 包含的 `static inline` 钩子为 verified。
- [x] `zhixianxunji` 副本带 context/accessor 参数 dry-run 为 `ready=true && check_ok=true`；原工程未修改。
- [x] `blink_demo` 补真实函数与有效连线后 dry-run 0 blocker；legacy golden 不变。
- [x] `component_binding_demo` 的 `raw/value` 端口名由迁移器保留为 v2 显式 ports 与绑定参数，legacy golden 不变；显式 context 参数后 0 blocker。
- [x] apply 只在 `ready && check_ok && token 匹配` 时写盘；blocker、错误 token 均不写盘。
- [x] 备份包含原 `efw.json`/`layout.json` 字节与 manifest；同摘要复用，不同内容报 `backup-conflict` 不覆盖。
- [x] 原子写失败或 post-check 失败后原字节完全恢复，新建的 `layout.json` 删除，迁移记录不落盘。
- [x] 回滚本身失败时报告 `restore-failed`，且迁移锁仍在 finally 中释放，不会永久 `migration-busy`。
- [x] 复用已有备份前核对实际文件字节；字节或 manifest 被篡改时报 `backup-conflict`。
- [x] post-check 沿用 apply 的 `--define`；v1 顶层 `build` 归一为 v2 必填结构后保留。
- [x] 绑定、accessor 与钩子只接受 `definition=True` 的 verified 事实，声明不能代替实现。
- [x] 相同 token/operation-id 重复 apply 返回 `already-applied`，不重复备份；v2 工程返回 `noop`。
- [x] operation-id 冲突、迁移锁占用、无效 operation-id 报输入错误且不写盘。
- [x] token 覆盖模型、源码、注册表、context、有效构建上下文与工具链；`--define/--context-*` 变化会改变 token。
- [x] CLI `--dry-run/--apply` 互斥；退出码 0/1/2 与规格一致。
- [x] 三个真实样本副本完成 apply 并通过 `check_project`；component 生成物含 `.scale = 1.0f` 与 `read_temperature(&efw_context_sensor1)`。
- [x] `tools\gate.py` 全部 PASS（studio/legacy/compiler/runtime/gen-types/catalog/golden）。
- [x] 未修改 `examples/zhixianxunji/**`、`efw/**`、`efw_studio/service.py`、前端与用户未提交文件。
