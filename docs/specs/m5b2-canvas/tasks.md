# M5-b2 任务清单

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m5b2-canvas/spec.md)

## T1 connection.check 后端
- [x] `efw_studio/studio/v2.py`：`STUDIO_V2_METHODS` 追加 `blueprint.connection.check`。
- [x] 新增 `connection_check(path, from_node, from_port, to_node, to_port, channel=None, model=None, id=None)`。
- [x] 基线/候选各执行一次 `check_project`，按诊断 `id` 差集返回“新增诊断”；`ok` 只看新增 error。
- [x] 返回 `channel/link/from/to/diagnostics`；data 连线补 `read:"current"`。
- [x] `efw_studio/service.py` 与 `desktop/main.mjs` 各追加一行（不改用户已有改动）。
- [x] 验证：`tests/studio/test_connection_check.py` 覆盖合法、通道不符、未知端口、fan-in、v1、草稿模型、参数校验；`test_v2_service.py` capabilities 断言。

## T2 CanvasViewModel 适配层
- [x] 新建 `ui/components/v2CanvasModel.ts`：类型、`buildCanvasModel`、`withNodePosition`、`withView`、`uniqueLinkId`、稳定自动布局。
- [x] 端口只取 resolved；resolved 缺失时按 components 降级且不伪造端口。
- [x] 连线两端必须同层；诊断按 `node_id/link_id` 计数。
- [x] 模块视图取 `layout.views[graphId]`；主蓝图层固定默认视图。
- [x] `ui/types.ts` 增加 v2 resolved/link/save DTO。

## T3 v2 画布渲染与层级
- [x] 新建 `ui/components/V2Canvas.tsx`：SVG 节点卡、端口、连线、选中态、诊断徽标。
- [x] 双击 module 进入子图；面包屑返回主蓝图。
- [x] 空白拖动平移、滚轮缩放；主蓝图视图仅本地。
- [x] 验证：`tests/ui-v2-canvas.test.mjs` 断言节点按 layout 坐标渲染、进入/返回层级。

## T4 布局拖动与自动保存
- [x] 节点拖动只更新本地 layout；`mouseup` 调 `blueprint.save`（model + layout + 双 revision）。
- [x] 模块视图停止操作 600ms 后保存 `views[graphId]`。
- [x] 保存串行化，保存中禁用编辑；失败显示错误且保留本地草稿。
- [x] 验证：e2e 拖动后轮询 `layout.json` 坐标变化，`efw.json` 语义不变；模块视图写入 `views.m`。

## T5 连线校验、创建与删除
- [x] 输出端口拖到输入端口后调用 `blueprint.connection.check`（传当前草稿 model）。
- [x] `ok` 才追加 `link` 并保存；失败提示首条 error，不写盘。
- [x] 选中连线 Delete/Backspace 或检查器按钮删除并保存。
- [x] 验证：e2e 非法拖拽 revision 不变；合法拖拽 `efw.json` 出现新 link。

## T6 检查器与绑定编辑
- [x] 只读信息：ID/type/parent/task_id/binding_status/端口表。
- [x] props 标量编辑：数字失焦提交，布尔/枚举立即提交。
- [x] adapter/preset 绑定：init/run/stop 函数下拉（按模块 source_dir 过滤 `kind === 'def'`）；run 必填不提供空选项。
- [x] 选择函数生成 args/returns；支持改参数来源与返回方式；改动即保存。
- [x] 验证：e2e 移除 init 绑定后 `efw.json` 落盘，保存后分析仍返回 resolved。

## T7 页面接入与默认入口
- [x] `V2PlanPanel` 接入 `V2Canvas`，保留既有 `data-id` 与检查/预览/提交按钮。
- [x] `Editor.tsx` 持有 v2 草稿/布局/revision 状态，保存回调更新；页签与面包屑改“蓝图 v2”。
- [x] v2 工程默认进入画布；v1 legacy 路径不变。
- [x] 验证：`tests/ui-v2.test.mjs` 原 3 条全绿（未改其文件）。

## T8 文档、门禁与提交
- [x] 更新 `docs/designs/blueprint-v2.md`、`docs/ARCHITECTURE.md` 的 B2 契约与状态。
- [x] 运行 `npm run typecheck`、`python tools/gen_types.py --check`、`tests/studio`、`tests/compiler`、`tests/bridge`、`tests/ui-v2`、`tests/ui-v2-canvas`、`python tools/gate.py`，全部通过。
- [x] 工作区隔离：未暂存/未提交；`efw/**`、`examples/**` 及 `service.py`/`desktop/main.mjs` 中的用户既有改动保持原样。
- [x] 提交信息已准备：`feat(studio): v2 canvas with layout persistence and connection checks`（提交动作待用户明确授权后执行）。
