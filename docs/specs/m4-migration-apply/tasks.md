# M4 任务清单

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m4-migration-apply/spec.md)

## T1 header TU 索引
- [x] `efw_studio/source/toolchain.py` 新增 `index_header_unit`：`-x c` + stdin `#include`，沿用构建上下文与 known-path 过滤。
- [x] `efw_studio/source/c_provider.py` 新增 `collect_header_facts`，失败转 warn，不升级 discovery。
- [x] `efw_studio/cli.py::load_snapshot` 与 `efw_studio/migration/dryrun.py` 合并头文件函数事实。
- [x] 验证：`test_toolchain.py` 新增 static inline 正例、不可编译头反例；真实 `zhixianxunji` 钩子 verified。
- [x] 验证：`zhixianxunji` 副本带 context/accessor 参数 dry-run 为 `ready=true && check_ok=true`。

## T2 样本清理
- [x] `component_binding_demo`：不改端口名；迁移器保留 `processor1.raw`、`actuator1.value` 为 v2 显式 ports 与绑定参数名。
- [x] `examples/blink_demo`：补 `read_light/process_light/write_led` 与绑定，移除无话题 `pub1` 及连线、删除 `scale`，修正 `source_dir` 与 `gpio.c` include。
- [x] 验证：两个样本 dry-run 0 blocker；component 带 context 参数就绪；legacy golden 保持通过。

## T3 apply 核心
- [x] 新建 `efw_studio/migration/apply.py`：`ApplyReport`、`apply_migration`。
- [x] 实现备份 `.efw/backups/<digest>/`（manifest + 原字节），同摘要复用、不同内容 `backup-conflict`。
- [x] 实现原子写 `efw.json`/`layout.json`、失败与 post-check 失败回滚、原本不存在的 layout 删除。
- [x] 实现 `.efw/migrations/<operation-id>.json`、重复 operation 幂等、token 冲突、`.efw/migrate.lock`。
- [x] 验证：`test_migration_apply.py` 成功、幂等、blocker、错误 token、operation 冲突、锁、备份冲突、注入失败回滚。

## T4 token 与 CLI
- [x] `dryrun._assemble_token` 加入 build 上下文与 toolchain id。
- [x] `cli.py` 增加 `--apply/--token/--operation-id`，与 `--dry-run` 互斥；JSON 增加 `mode/status/operation_id/backup/files/check_ok`。
- [x] 退出码：0 成功/幂等/noop，1 blocker/post-check 失败，2 输入与冲突。
- [x] 验证：`test_migration_apply.py` 覆盖 CLI 参数与退出码。

## T5 真实样本副本验收
- [x] `component_binding_demo` 副本：显式 context 参数 dry-run → apply → `check_ok`；生成物含 `.scale = 1.0f` 与 `read_temperature(&efw_context_sensor1)`。
- [x] `blink_demo` 副本：dry-run → apply → `check_ok`。
- [x] `zhixianxunji` 副本：context/accessor 参数 dry-run → apply → 再次 check 无 error；不修改原工程。
- [x] 验证：以上进入 `test_migration.py` 或 `test_migration_apply.py`，无工具链时 skip。

## T6 文档与盘点
- [x] 更新 `docs/reports/m4-migration-inventory.md`：样本 blocker 归零、apply 用法与备份位置。
- [x] 更新 `docs/designs/blueprint-v2.md` §12.1/§12.3 实现状态。
- [x] 重跑 `inventory examples --json` 与三个 `migrate --dry-run`，记录结果。

## T7 全量门禁与提交
- [ ] 运行 `tools\gate.py`，确认全部 PASS。
- [ ] 只暂存本规格列出的文件；不触碰 `examples/zhixianxunji/**`、`efw/**`、`efw_studio/service.py`、前端与用户未提交文件。
- [ ] 提交信息建议：`feat(migration): apply with backups, rollback and real samples`。
