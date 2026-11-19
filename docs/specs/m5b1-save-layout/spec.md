# M5-b1 规格：布局分离与蓝图保存事务

日期：2026-11-17
> 2026-11-19 更新：迁移功能已删除；本文件仅保留历史设计记录。
范围：`schemas/layout.schema.json`、`efw_studio/studio`、`efw_studio/project.py`、`efw_studio/service.py`、`desktop/main.mjs`、`ui` 的布局读取与警告展示、测试与文档。
不包含：v2 画布编辑、拖拽自动保存、默认入口全局切换（M5-b2）。

## 1. 现状证据

- 迁移已生成 `layout.json`，但 [project.open_project](file:///d:/efw_studio/efw_studio/project.py#L446-L477) 不读取它；UI 仍从 `efw.json` 的 `x/y` 取坐标。
- [file.write](file:///d:/efw_studio/efw_studio/project.py#L736-L745) 只支持单文件 revision；没有同时提交模型与布局的事务，也没有 operation_id 幂等记录。
- M4/apply 与 v2 生成各自实现了局部的备份、回滚与 `.efw/` 记录；缺少可复用的保存事务引擎。
- 设计契约已冻结：`blueprint.save {path, model, layout?, revisions, operation_id}`，layout 不进入检查/生成结果（§8.4、§18.4、§23.6）。
- 现有 legacy 画布仍把坐标写进 `efw.json`；B1 只建立新契约，不切换画布写入路径。

## 2. 目标

1. 定义闭合 `layout.json` schema：节点坐标、折叠、视图变换；缺失/损坏不阻止语义编译。
2. `project.open` 对 v2 返回 `layout/layout_revision/layout_error/capabilities`，并给出布局警告。
3. 新增 `blueprint.save`：双文件 revision 校验、operation_id 幂等、journal、失败回滚、崩溃恢复。
4. 保存不过滤未知字段、不自动迁移、不生成/构建；保存后返回分析结果或分析错误，但保存本身不回滚。
5. UI 在 B1 只读取布局并展示警告；拖动与自动保存留给 B2。

## 3. 决策

**D1 layout schema**
```json
{
  "version": 1,
  "nodes": { "sensor": { "x": 200, "y": 120, "collapsed": false } },
  "views": { "sensing": { "tx": 40, "ty": 20, "scale": 1 } }
}
```
`nodes` 键为稳定组件 ID；`x/y/tx/ty` 必须 finite，`scale` 在 `0.1–4`；`additionalProperties:false`。缺失文件等价 `{"version":1,"nodes":{},"views":{}}`，revision 为空串。

**D2 读取与警告**
`efw_studio/studio/layout.py` 负责读取/校验：
- JSON 非法、顶层不是对象、version 非 1 → `layout_error`，返回空布局，保留磁盘字节，不覆盖。
- 节点 ID 不在当前模型、条目字段非法、坐标非 finite → `layout_warnings`，丢弃对应条目但保留其余布局。
- 布局不参与 `blueprint.check`、不进入 `input_fingerprint`、不阻止生成。

**D3 blueprint.save 请求/响应**
沿用 §18.4：
```ts
interface BlueprintSaveRequest {
  path: string;
  operation_id: string;
  model: Record<string, unknown>;
  layout?: Record<string, unknown>;
  revisions: { model: string; layout?: string };
}
interface BlueprintSaveResponse {
  saved: true;
  operation_id: string;
  revisions: { model: string; layout?: string };
  analysis: Record<string, unknown> | null;
  analysis_error?: { code: string; message: string };
}
```
`model` 必须是 JSON 对象；`revisions.model` 必填；请求写 layout 时 `revisions.layout` 必填（目标不存在用空串）。不提供 `--force` 或跳过 revision 的路径。

**D4 事务与幂等**
- 新模块 `efw_studio/studio/transaction.py`：operation 记录 `.efw/operations/<id>.json`，状态 `prepared/committing/committed/rolled_back/blocked`；请求摘要绑定 method + 业务参数（不含 RPC request id）。
- `committed` 重放在 revision 检查前返回历史结果；同 ID 不同参数 → `CONFLICT`。
- 项目写锁 `.efw/write.lock` 使用 `O_CREAT|O_EXCL`；存在即 `TRANSACTION_PENDING`，不自动按时间抢锁。
- journal 记录每个文件的 before/after 字节摘要；写入前先校验两个 revision，任一冲突则零写入。
- 写 `efw.json`/`layout.json` 使用 tempfile+`os.replace`；任一步失败按 journal 恢复旧字节，原本不存在的 layout 删除。
- 启动或下一次保存前发现 `prepared/committing` 且无 committed 标记：只在文件等于 before/after 时回滚；第三方内容 → `blocked`，不自动覆盖。

**D5 保存后分析**
保存成功后调用 v2 `blueprint.check`（重新读磁盘）；返回 `analysis`。分析失败或索引不可用返回 `analysis:null + analysis_error`，**不回滚已保存文件**，UI 不能因此重复提交旧 revision。业务诊断有 error 也不撤销保存。

**D6 open 契约**
`project.open` 对 v2 增加：
- `layout`：校验后的布局对象；
- `layout_revision`：原始字节 revision，缺失为空串；
- `layout_error`：`{code,message}` 或 `null`；
- `layout_warnings[]`：`{code,message,node_id?}`；
- `capabilities: {blueprint_save:true, layout:true}`。
v1 返回空布局与空 revision，保持 legacy 行为；不读取 `layout.json` 影响 v1 画布。

**D7 UI B1 边界**
- `Opened` 类型增加 layout 字段；v2 模式在计划面板显示 `layout_error/layout_warnings`。
- 不改变画布拖拽写入；本阶段不调用 `blueprint.save`。
- `blueprint.save` 先以服务测试固定契约，B2 再接画布。

**D8 与既有事务的关系**
B1 只把 `blueprint.save` 落到通用事务引擎；`generate.v2.commit` 与 `project.migrate.commit` 暂不迁移到该引擎（B2 统一）。三者共享 `.efw/write.lock` 的约束在 B2 完成，B1 不声称已解决跨操作并发。

## 4. 文件级改动

| 文件 | 改动 |
|---|---|
| `schemas/layout.schema.json`（新建） | 闭合布局 schema |
| `tools/gen_types.py` | 增加 layout TS/Python 生成目标 |
| `efw_studio/studio/layout.py`（新建） | 读取、校验、警告、空布局 |
| `efw_studio/studio/transaction.py`（新建） | operation 记录、journal、锁、恢复 |
| `efw_studio/studio/v2.py` | `blueprint_save` 包装 |
| `efw_studio/service.py` | dispatch 追加 `blueprint.save`（保留用户改动） |
| `desktop/main.mjs` | METHODS 追加（保留用户改动） |
| `efw_studio/project.py` | `open_project` v2 layout 字段 |
| `ui/types.ts`、`ui/components/V2PlanPanel.tsx` | 展示布局错误/警告 |
| `tests/studio/test_layout.py`（新建） | schema/读取/警告/损坏 |
| `tests/studio/test_transaction.py`（新建） | revision、幂等、journal、恢复、锁 |
| `tests/studio/test_blueprint_save.py`（新建） | RPC 成功/冲突/未知字段/分析失败不回滚 |
| `docs/ARCHITECTURE.md`、`docs/designs/blueprint-v2.md` | 保存契约与 B1 状态 |

## 5. 验证标准

1. `layout.json` 缺失、损坏、节点过期分别返回空布局/`layout_error`/`layout_warnings`，语义 check 仍可继续。
2. `blueprint.save` 双 revision 任一不匹配时不写任何文件，返回 `CONFLICT`，草稿保留。
3. 成功保存返回新的 model/layout revision；`efw.json` 的未知字段原样保留。
4. 同 operation_id 同参数重放返回历史结果；不同参数 `CONFLICT`；`prepared/committing` 恢复按 journal 回滚。
5. 写入中途注入失败后两个文件都恢复原字节；首次创建的 layout 被删除。
6. 保存后分析失败返回 `analysis:null/analysis_error`，文件仍为已保存版本。
7. `npm run typecheck`、`gen-types --check`、`tests/studio`、`tests/compiler`、`tests/bridge`、`tools\gate.py` 全部通过。

## 6. 非目标

- 不做 v2 画布拖拽、自动保存、候选连线；这些属于 M5-b2。
- 不删除 legacy 画布，不切换默认示例。
- 不统一 generate/migrate 到新事务引擎，不实现 `project.operation.get` 的 UI。
- 不修改 `examples/zhixianxunji/**`、`efw/**` 与用户未提交文件内容。
