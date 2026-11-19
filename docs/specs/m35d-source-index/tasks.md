# M3.5-d 任务清单

> 2026-11-19 更新：迁移器与迁移盘点文件已删除；T5/T6 中的迁移部分仅保留历史记录。

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m35d-source-index/spec.md)

## T1 工具链索引模块
- [x] 新建 `efw_studio/source/toolchain.py`。
- [x] 实现 `BuildContext`、`Toolchain`、`UnitIndex`、`detect_toolchain`、`read_keil_build`、`build_context`、`index_unit`、`parse_aux_info`、`collect_record_facts`。
- [x] 验证：`test_toolchain.py` 的 aux 解析、Keil XML、工具探测用例。

## T2 快照与记录事实
- [x] `efw_studio/source/snapshot.py` 增加 `FieldFact`、`RecordFact`、`SourceIndexSnapshot.records/find_record`，`build_index(records=...)` 与 `ambiguous-record`。
- [x] 验证：`test_source_snapshot.py` 新增记录合并与冲突用例。

## T3 索引接线与降级
- [x] `efw_studio/source/c_provider.py` 支持 toolchain provider，单 TU 失败回退 pycparser。
- [x] `efw_studio/cli.py::load_snapshot` 构造上下文、收集记录事实、build hash 含上下文。
- [x] `efw_studio/compiler/pipeline.py::check_project` 合并索引诊断。
- [x] 验证：`test_toolchain.py` 真实 `component_binding_demo`；无工具链时 skip 且 warn 不阻断。

## T4 context.initial 解析与生成
- [x] `efw_studio/compiler/resolve.py::_build_contexts` 按记录事实校验字段/类型/范围，使用新 reason。
- [x] `efw_studio/compiler/codegen.py::_context_declarations` 生成指定初始化。
- [x] 验证：`test_resolve.py` 五个新用例；`test_pipeline.py` 初始化器文本与字段顺序。

## T5 迁移 scale 与 Keil 上下文
- [x] `efw_studio/migration/dryrun.py`：`plan_migration(..., defines=None)`，读 Keil defines/include，候选 context 头文件记录事实，`scale → context.initial`。
- [x] `efw_studio/cli.py`：`migrate --define` 可重复参数。
- [x] 验证：`test_migration.py` 新用例；`component_binding_demo` blocker 6 → 2。

## T6 样本盘点与文档
- [x] 重跑 `inventory examples --json` 与两个 `migrate --dry-run`。
- [x] 更新 `docs/reports/m4-migration-inventory.md`（blocker 分布、§3.4）。
- [x] 更新 `docs/designs/blueprint-v2.md` §23.2 与 §9 context initial 状态。

## T7 全量门禁与提交
- [x] 运行 `tools\gate.py`，确认 tests/studio、tests/legacy、tests/compiler、tests/runtime、gen-types、catalog、golden 全部 PASS。
- [x] 只暂存本规格列出的文件；不触碰 `examples/**`、`efw/**`、`efw_studio/service.py`、前端与用户未提交文件。
- [x] 提交信息建议：`feat(source): verified toolchain index and context initializers`。
