# M4 规格：迁移 apply、真实样本与回退

日期：2026-11-17
范围：`efw_studio/migration`、`efw_studio/source`、`efw_studio/cli.py`、两个 Host 样本、测试与报告。
不包含：默认入口切换（M5）、生成器写 checked-in `generated/`、目标编译/烧录（M6/M7）、修改 `examples/zhixianxunji/**` 的用户未提交内容。

## 1. 现状证据

- [cli.py](file:///d:/efw_studio/efw_studio/cli.py#L197-L200) 的 `migrate` 只接受 `--dry-run`，`--apply` 直接返回 2，不写任何文件。
- [dryrun.py](file:///d:/efw_studio/efw_studio/migration/dryrun.py#L75-L108) 已能生成候选模型、布局、诊断与 token；token 覆盖模型、源码摘要、v1/v2 注册表、context 与编译器版本，**不覆盖** `build.defines/include_roots` 与工具链身份。
- [dryrun.py](file:///d:/efw_studio/efw_studio/migration/dryrun.py#L147-L187) 已按 Keil 工程构建上下文索引 TU；`zhixianxunji` 的 19 个 `binding-unverified` 已归零。
- `zhixianxunji` 的 record 转换钩子 `Efw_*_FromContext/ToContext` 是 [efw_messages.h](file:///d:/efw_studio/examples/zhixianxunji/mishiduobao_f103/Core/Inc/efw_messages.h#L33) 中的 `static inline` 函数，没有任何 `.c` 包含该头文件；GCC aux-info 只记录被编译 TU 实际包含的声明，因此这些钩子没有 verified 事实。带 `--context-accessor RobotContext_Global` 复跑后仍有 6 个 `hook-function-unverified`。
- `component_binding_demo` 的旧端口 `processor1.raw`、`actuator1.value` 与 v2 契约不符（2 个 `unknown-port`）；`scale` 在显式 context 参数下已能进入 `context.initial`。
- `blink_demo` 有 3 个空函数绑定、无话题的发布者和无对应属性的 `scale`，共 5 个 blocker；它不是有效的 v1 样本。
- 现有 `fsutil.atomic_write` 提供 tempfile + `os.replace`；`.efw/` 已用于可重建索引，尚无备份或迁移记录。

## 2. 目标

1. 让 `zhixianxunji` 副本在显式 `--context-accessor` 下达到 `ready=true && check_ok=true`：为模型引用的 record 头文件建立 **header TU 索引**，把 `static inline` 钩子升级为 verified。
2. 清理两个陈旧 Host 样本，使 `component_binding_demo` 与 `blink_demo` 在副本上可完整迁移。
3. 实现 `migrate --apply --token --operation-id`：token 比对、备份、原子提交、迁移后 `check` 无 error、失败回滚。
4. 实现幂等与并发保护：重复 operation-id 不重复写、不重复备份；token/operation 冲突拒绝写盘。
5. 用真实样本副本验证「迁移后行为等价」：候选模型 `check_ok`，生成物保持原数据链与 scale 语义。

## 3. 决策

**D1 header TU 索引**
`index_unit` 只编译 `.c`，无法覆盖仅被模型引用、未被任何 TU 包含的头文件。新增 `index_header_unit(project_root, relative, context, toolchain, known_paths)`：以 `-x c -fsyntax-only -aux-info` 编译 stdin 内容 `#include "<relative>"`，cwd 为工程根，沿用同一构建上下文与已知路径过滤。成功才产生 verified 事实；头文件不能独立编译时返回 `UnitIndex(ok=False)`，由调用方转成 warn，不回退升级。

**D2 钩子事实接线**
`load_snapshot` 与 `plan_migration` 在收集 record 字段事实的同一批头文件上调用 `index_header_unit`，把函数事实并入总事实后再 `build_index`。同一函数在 `.c` 与头文件中出现时按现有冲突规则处理；只有 `definition=True` 的事实可用于钩子校验。

**D3 token 作用域**
`_assemble_token` 加入有效构建上下文（`build.as_dict()`）与 `toolchain.compiler_id`。`--define`、`--context-*` 改变索引结果时必须改变 token；apply 要求重复传入与 dry-run 相同的参数，否则报 token 不匹配，不猜测。

**D4 apply 前置条件**
apply 只接受：`source_version == 1`、`ready == true`（无 error 级诊断）、`candidate/layout` 非空、`check_ok is True`、token 与重新计算结果一致、`operation-id` 匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`。任一不满足即拒绝且不写盘。`--force` 不存在，argparse 直接拒绝未知参数。

**D5 备份**
原文件备份到 `.efw/backups/<original-digest>/`：
- `files/efw.json`、`files/layout.json`（后者仅在原文件存在时）；
- `manifest.json` 记录 `migration_version/token/original_digest/created_at/files[{path,sha256,existed}]`；
- `original-digest` 由原 `efw.json` 与 `layout.json` 字节摘要计算。
同摘要目录已存在且内容一致时复用；内容不一致时报 `backup-conflict`，不覆盖。

**D6 原子提交与回滚**
备份完成后依次写 `efw.json`、`layout.json`（`json.dumps(..., ensure_ascii=False, indent=2) + "\n"`，tempfile + `os.replace`）。任一步写入或迁移后检查失败，按 manifest 恢复原字节；原本不存在的 `layout.json` 删除；删除本次迁移记录；保留备份供人工恢复。

**D7 迁移后检查**
写盘后重新 `load_snapshot()` 并 `check_project()`。check 有 error 视为失败，恢复原文件并返回 `post-check-failed`；成功才写 `.efw/migrations/<operation-id>.json` 并返回 `status="applied"`。apply 不调用生成器、不构建、不烧录。

**D8 幂等与并发**
- 已完成记录存在且 operation-id 相同、token 相同时，返回 `status="already-applied"`，不写盘、不新建备份；token 不同报 `operation-id-conflict`。
- 工程已是 v2 且无记录时返回 `status="noop"`、`changed=false`，不写盘。
- 使用 `.efw/migrate.lock`（`O_CREAT|O_EXCL`）避免并发 apply；存在即报 `migration-busy`，退出 2；finally 删除锁。

**D9 CLI 与退出码**
```text
efw migrate <project> --dry-run [--json] [--context-*] [--define ...]
efw migrate <project> --apply --token <token> --operation-id <id> [--json] [--context-*] [--define ...]
```
- `--dry-run` 与 `--apply` 互斥且必须二选一；apply 缺 token/operation-id 返回 2。
- 退出码：0 = applied/already-applied/noop；1 = blocker 或 post-check 失败（原文件已恢复）；2 = 输入、token 冲突、operation 冲突、锁冲突、IO 错误。
- JSON 增加 `mode/status/operation_id/backup/files/check_ok`；原有 dry-run 字段保持兼容。

**D10 样本清理**
- `component_binding_demo`：**不改端口名**。迁移器把链接中真实的 data 端点（`processor1.raw`、`actuator1.value`）保留为 v2 显式 ports 与绑定参数名，避免破坏 legacy generator 的 golden 行为。
- `blink_demo`：补 `read_light/process_light/write_led` 三个真实函数与绑定，移除无话题的 `pub1` 及其连线，删除无对应属性的 `scale`，模块 `source_dir` 修正为 `src`；保留模块/任务与布局。
- `zhixianxunji` 不改动；验收在临时副本上用 `--context-type RobotContext --context-header Core/Inc/robot_context.h --context-accessor RobotContext_Global`。

## 4. 文件级改动

| 文件 | 改动 |
|---|---|
| `efw_studio/source/toolchain.py` | `index_header_unit`；复用 include/define/aux 解析 |
| `efw_studio/source/c_provider.py` | `collect_header_facts` 合并头文件事实与 warn |
| `efw_studio/cli.py` | `load_snapshot` 加入头文件事实；`migrate --apply/--token/--operation-id`；JSON/退出码 |
| `efw_studio/migration/dryrun.py` | token 加入 build/toolchain；`MigrationReport` 补充 apply 所需元数据 |
| `efw_studio/migration/apply.py`（新建） | `apply_migration`、备份/原子写/回滚/记录/锁、`ApplyReport` |
| `examples/component_binding_demo/efw.json`、`README.md` | 不改；迁移器保留旧 data 端口名 |
| `examples/blink_demo/efw.json`、`src/app.c`、`src/app.h`、`board/gpio.c` | 补齐真实函数与有效连线，修正 `source_dir` 与缺失的 `<stdint.h>` |
| `efw_studio/migration/dryrun.py` | 迁移器按链接端点保留旧 data 端口名，并用于绑定参数 |
| `tests/compiler/test_toolchain.py` | header TU 索引正反例；真实 `zhixianxunji` 钩子 verified |
| `tests/compiler/test_migration.py` | 两个 Host 样本迁移就绪 |
| `tests/compiler/test_migration_apply.py`（新建） | apply 成功/回滚/幂等/token/锁/备份冲突 |
| `docs/reports/m4-migration-inventory.md` | 样本状态、apply 用法与结果 |
| `docs/designs/blueprint-v2.md` | §12.1/§12.3 实现状态 |

## 5. 验证标准

1. `zhixianxunji` 副本 dry-run：`ready=true`、`check_ok=true`、0 error；6 个钩子为 verified。
2. `component_binding_demo` 副本带 context 参数 dry-run：0 blocker；apply 后 `check_ok=true`，备份含原始两文件，生成物出现 `read_temperature(&efw_context_sensor1)` 与 `.scale = 1.0f`。
3. `blink_demo` dry-run：0 blocker；apply 成功。
4. apply 反例：blocker、错误 token、源码变化后的旧 token、operation-id 冲突、已存在锁、备份冲突均不写盘；写入/post-check 注入失败后原文件字节完全恢复。
5. 幂等：同一 token/operation-id 第二次 apply 返回 `already-applied`，文件与备份不变；v2 工程返回 `noop`。
6. `tools\gate.py` 全部 PASS；不修改 `efw/**`、`efw_studio/service.py`、前端与用户未提交文件。

## 6. 非目标

- 不做 `--force`、不做自动生成/构建/烧录、不改默认示例之外的工程。
- 不实现 M5 的默认入口切换或前端迁移按钮。
- 不把 header 索引扩展到整个 include 树；只处理模型声明的 record 头文件。
