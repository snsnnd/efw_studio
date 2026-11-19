# M5-b2 规格：v2 画布、布局持久化与连线校验

日期：2026-11-17
> 2026-11-19 更新：v1 支持与迁移面板已删除；本文件仅保留历史设计记录。

范围：`efw_studio/studio/v2.py`、`efw_studio/service.py`、`desktop/main.mjs`、`ui` 的 v2 画布与适配层、测试与文档。
前置：M5-a（版本门禁/迁移/v2 生成）与 M5-b1（layout 契约、`blueprint.save` 事务）已完成。
不包含：节点新增/删除、状态机编辑、legacy 画布删除、`generate.v2`/`migrate` 迁移到新事务引擎。

> 实施结果（2026-11-17）：v2 画布已完成；legacy `BlueprintCanvas`/`Blueprint*.tsx` 已删除，v1 工程只保留迁移面板。下文“不删除 legacy 画布”是当时的范围声明。

## 1. 现状证据

- `project.open` 已对 v2 返回 `layout/layout_revision/layout_error/layout_warnings/capabilities`（[project.py](file:///d:/efw_studio/efw_studio/project.py)）。
- `blueprint.save` 已支持 model+layout 双 revision、operation_id 幂等与回滚（[v2.py](file:///d:/efw_studio/efw_studio/studio/v2.py)、[transaction.py](file:///d:/efw_studio/efw_studio/studio/transaction.py)）。
- v2 页签仍只有 [V2PlanPanel.tsx](file:///d:/efw_studio/ui/components/V2PlanPanel.tsx) 的只读执行计划；`BlueprintCanvas` 按 v1 `EfwModel` 推导端口与坐标，不能直接承载 v2。
- 编译器的权威端口/连线规则在 [resolve.py](file:///d:/efw_studio/efw_studio/compiler/resolve.py#L713-L880)：通道、类型、fan-in、跨层级、话题路由、状态迁移都已有诊断；缺的是“候选连线”RPC。
- `layout.json` 的 `views` 键只允许模块 ID（[layout.py](file:///d:/efw_studio/efw_studio/studio/layout.py#L110-L133)），主蓝图层没有可持久化视图键。

## 2. 目标

1. 新增 `blueprint.connection.check`：对候选 `from/to` 连线做编译器级校验，返回可落盘的 link 形状与新增诊断。
2. 新增纯函数 `CanvasViewModel` 适配层：`resolved + model + layout → 画布节点/端口/连线/视图`，resolved 缺失时按模型降级。
3. v2 页签内渲染可交互画布：层级进入、平移缩放、节点拖动。
4. 拖动只写 `layout`，经 `blueprint.save` 自动保存；语义编辑（连线/属性/绑定）同样走 `blueprint.save`。
5. 连线先调用 `blueprint.connection.check`，只有 `ok` 才写入模型；失败只提示诊断，不落盘。
6. v2 工程默认进入 v2 画布；v1 的 legacy 蓝图与迁移入口保持不变。

## 3. 决策

### D1 `blueprint.connection.check` 契约

请求：

```ts
interface ConnectionCheckRequest {
  path: string;
  from_node: string; from_port: string;   // Python 关键字限制：请求用扁平字段
  to_node: string; to_port: string;
  channel?: 'event' | 'data';       // 省略时按源端口推导
  model?: Record<string, unknown>;  // 省略时读磁盘 efw.json；画布草稿必须传
  id?: string;                      // 候选连线 ID，默认 "candidate"
}
```

响应：

```ts
interface ConnectionCheckResponse {
  api_version: 2;
  model_version: 2;
  ok: boolean;                       // 新增诊断中没有 error
  channel: 'event' | 'data';
  link: {
    id: string; kind: 'connection'; channel: 'event' | 'data';
    from: { node: string; port: string };
    to: { node: string; port: string };
    read?: 'current';
  };
  from: ResolvedPort | null;
  to: ResolvedPort | null;
  diagnostics: V2Diagnostic[];       // 相对基线的“新增”诊断
}
```

实现要点（`efw_studio/studio/v2.py`）：

- 新增函数 `connection_check(path, from_node, from_port, to_node, to_port, channel=None, model=None, id=None)`。
- 版本门禁：磁盘工程必须 v2；`model` 必须是对象且 `version == 2`；字符串参数非空；`channel` 只接受 `event|data`。
- 基线 = `model` 或磁盘模型；候选 = 基线深拷贝后追加 `link`。
- 用 `load_snapshot(root)` 取得 registry/source_index，再用 `dataclasses.replace(snapshot, model=...)` 分别对基线、候选执行 `check_project`。
- “新增诊断” = 候选诊断中 `id` 不在基线 `id` 集合内的条目；`ok = 新增中无 error`。不按 link_id 过滤，确保 fan-in、任务归属、话题路由等间接错误也能被捕获。
- 端口元数据从基线 `checked.graph.nodes` 取；缺失时返回 `null`，由候选诊断说明原因。
- `channel` 省略时取源端口 channel；源端口不存在时取目标端口 channel；都缺失时取 `event`。
- data 连线写入 `read: "current"`，与迁移产物一致。
- `STUDIO_V2_METHODS` 追加该方法；`efw_studio/service.py` 调度表与 `desktop/main.mjs` 的 `METHODS` 各追加一行（只追加，不改用户已有改动）。

### D2 `CanvasViewModel` 适配层

新建 `ui/components/v2CanvasModel.ts`（纯函数，无 React）：

```ts
interface CanvasPort { name; label; channel; value_type; required; slotId?; topicId? }
interface CanvasNode {
  id; type; role?; label; parent?; taskId?; x; y; collapsed?;
  inputs: CanvasPort[]; outputs: CanvasPort[];
  bindingStatus?: string; errorCount: number; warnCount: number;
}
interface CanvasLink { id; kind; channel; from; to; read?; priority?; errorCount; warnCount }
interface CanvasView { tx; ty; scale }
interface CanvasModel { graphId?: string; nodes; links; view; modules }
```

- 输入：`model`（v2 草稿）、`resolved`（`blueprint.check` 的 `resolved`，可为 null）、`layout`、`graphId`、`diagnostics`。
- 节点范围：`graphId` 为空 → `parent` 为空的组件；否则 `parent === graphId`。只读 resolved 节点；resolved 缺失时按 `model.components` 降级（端口为空，不伪造端口）。
- 端口权威：只取 resolved `inputs/outputs`，保留 `channel/value_type/required/slot_id/topic_id`。
- 坐标：`layout.nodes[id]` 优先；缺失时按排序后的稳定网格自动摆放（4 列，列宽 240、行高 160、起点 40/40）。
- 连线：取 `model.links`，两端都必须在当前层；`channel` 缺省按 `event`；诊断按 `link_id`/`node_id` 计数。
- 视图：模块层取 `layout.views[graphId]`；主蓝图层固定 `{tx:40,ty:20,scale:1}`（B1 schema 不允许根视图键）。
- 纯函数：`buildCanvasModel(...)`、`withNodePosition(layout, id, x, y)`、`withView(layout, moduleId, view)`、`uniqueLinkId(model)`。

### D3 v2 画布交互

新建 `ui/components/V2Canvas.tsx`：

- 布局：左侧空/面包屑 + 画布 + 右侧检查器；复用 `bp-arch / bp-canvas / bp-props / bp-svg / bp-edge-*` 样式。
- 渲染：SVG 节点卡（宽 190、头 32、端口行 20），输入端口在左、输出端口在右；data 实线、event 虚线；选中高亮；诊断计数徽标。
- 节点拖动：`mousedown` 选中并开始拖；移动只更新本地 layout；`mouseup` 调 `blueprint.save`（model 原样 + layout）。
- 平移/缩放：空白处拖动平移、滚轮缩放；模块层在停止操作 600ms 后保存 `views[graphId]`；主蓝图层只保留本地视图。
- 连线：从输出端口拖到输入端口，`mouseup` 调 `blueprint.connection.check`（传当前草稿 model）。`ok` 才把返回的 `link` 追加进 `model.links` 并保存；失败用画布顶部提示第一条 error，不写盘。
- 删除连线：选中连线后 Delete/Backspace 或检查器按钮；删后保存。
- 双击 module 进入子图；面包屑返回主蓝图。
- 保存串行化：同一时刻只允许一个 `blueprint.save`；保存中禁用编辑控件；`operation_id` 使用 `crypto.randomUUID()`。
- 保存响应读取 `revisions["efw.json"]` / `revisions["layout.json"]` 作为下一次 revision，并用响应 `analysis` 刷新诊断。

### D4 检查器与绑定编辑

右侧检查器（选中节点时）：

- 只读：ID、type、parent、task_id、binding_status、端口表（方向/通道/类型/必填）。
- 属性：编辑模型里已存在的 `props` 标量（number/bool/string）；数字失焦提交，布尔/枚举立即提交；提交即保存。
- 绑定（`role` 为 `adapter` 或 `preset`，或节点已有 `bindings`）：
  - 阶段 `init/run/stop`；`run` 始终显示，`init/stop` 有值或角色允许时显示。
  - 函数下拉来源：`functions` 中 `kind === 'def'` 且 `scope` 位于所属模块 `source_dir` 下的条目；保留“未绑定”。
  - 选择函数时生成绑定：参数按顺序映射到 data 输入端口；若节点有 `context` 且参数类型包含其 `c_type` 基名，则映射为 `context`；返回类型为 `void` → `void`，包含 `status` → `status`，否则 → 首个 data 输出（无输出则 `void`）。
  - 参数来源可改为：未映射 / data 输入端口 / 已有 prop / context（仅节点声明 context 时）。
  - 返回方式可改为 `void/status/value`；`value` 时选择 data 输出端口。
  - 任一改动立即保存；编译器诊断经 `analysis` 回显。
- 不提供节点新增/删除与状态机编辑。

### D5 页面接入与默认入口

- `ui/types.ts` 增加 `V2ResolvedPort/V2ResolvedNode/V2Resolved/V2Link/V2LinkCheck/BlueprintSaveResult` 与 `V2PhaseBinding` 等手工 DTO（不改生成文件）。
- `ui/components/V2PlanPanel.tsx`：在执行计划卡片上方渲染 `V2Canvas`；新增 props：`model/layout/modelRevision/layoutRevision/functions/onSaved`。保留 `data-id="v2-plan-panel / v2-check / v2-preview / v2-commit / v2-diagnostics / v2-layout-warning"`，不破坏既有 e2e。
- `ui/pages/Editor.tsx`：
  - 新增 `v2Model/v2Layout/v2Revisions` 状态，项目变化时从 `project.model/project.layout/project.revision/project.layout_revision` 重置。
  - v2 页签标题与面包屑改为“蓝图 v2”；`v1` 分支保持原样。
  - 画布保存后更新上述状态；不调用 `reload()`，避免打断编辑。
  - `v2Mode` 打开时仍默认 `showBlueprint=true`，即默认进入 v2 画布；legacy 画布与迁移入口不动。
- `ui/styles/app.css`：只补 v2 画布需要的少量类（节点卡文字、端口标签、诊断徽标、空态），优先复用 `.bp-*`。

## 4. 文件级改动

| 文件 | 改动 |
|---|---|
| `efw_studio/studio/v2.py` | `STUDIO_V2_METHODS` 追加方法；新增 `connection_check` 与端口/诊断辅助函数 |
| `efw_studio/service.py` | 调度表追加 `blueprint.connection.check`（仅追加） |
| `desktop/main.mjs` | `METHODS` 追加同一方法（仅追加） |
| `ui/types.ts` | v2 resolved/link/save DTO |
| `ui/components/v2CanvasModel.ts`（新建） | 纯函数适配层 |
| `ui/components/V2Canvas.tsx`（新建） | 画布、拖动、连线、检查器、自动保存 |
| `ui/components/V2PlanPanel.tsx` | 接入画布，接收草稿与保存回调 |
| `ui/pages/Editor.tsx` | v2 草稿/布局/revision 状态与页签文案 |
| `ui/styles/app.css` | v2 画布样式补充 |
| `tests/studio/test_connection_check.py`（新建） | 有效/通道不符/端口缺失/fan-in/v1 门禁/草稿模型 |
| `tests/studio/test_v2_service.py` | capabilities 断言追加新方法 |
| `tests/ui-v2-canvas.test.mjs`（新建） | 画布渲染、拖动保存、非法连线不落盘、有效连线落盘 |
| `docs/designs/blueprint-v2.md`、`docs/ARCHITECTURE.md` | 连线校验契约与 B2 状态 |

## 5. 验证标准

1. `blueprint.connection.check` 对合法 `tick.tick → pub.run` 返回 `ok:true`、`channel:"event"`，`diagnostics` 为空。
2. 通道/类型/端口缺失/跨层级/fan-in 由候选解析新增诊断返回，`ok:false`，且不写任何文件。
3. v1 工程或 `model.version != 2` 返回 `NEEDS_MIGRATION`/`BAD_PARAMS`；空参数返回 `BAD_PARAMS`。
4. 画布按 `layout.nodes` 渲染；拖动节点后 `layout.json` 的坐标变化，`efw.json` 语义不变。
5. 合法端口拖拽后 `efw.json` 追加一条 link；非法拖拽只显示诊断，`efw.json`/`layout.json` revision 不变。
6. 选择绑定函数后保存的 `bindings` 能被 `blueprint.check` 解析；错误绑定显示编译器诊断。
7. `npm run typecheck`、`python tools/gen_types.py --check`、`tests/studio`、`tests/compiler`、`tests/bridge`（不改其文件）、`tests/ui-v2`、`python tools/gate.py` 全部通过。

## 6. 非目标

- 不新增/删除节点，不改 `schemas/*.schema.json`，不改生成类型。
- 不把 `generate.v2.commit` / `project.migrate.commit` 并入统一事务引擎。
- 不删除 legacy v1 画布、`BlueprintCanvas`、`MigrationPanel`。
- 不改 `examples/zhixianxunji/**`、`efw/**`、用户未提交的测试与启动脚本内容。
