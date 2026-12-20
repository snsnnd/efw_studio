# M5 规格收口记录：Studio v2

日期：2026-11-19

本文件记录当前 Studio v2-only 契约。早期阶段设计已经由当前实现取代；本文件不再描述不存在的兼容路径。

## 1. 当前范围

- Studio 工程模型唯一版本为 `efw.json` `version: 2`。
- `project.create`、`project.import` 创建 v2 模型。
- `project.open`、`blueprint.check`、`blueprint.save`、`blueprint.connection.check`、`generate.v2.*`、`build.run` 均要求 v2。
- 其他模型版本统一返回 `UNSUPPORTED`，不读取其字段、不转换、不回退到其他执行路径。
- 目标硬件烧录、HIL 与在线运行值不属于本阶段。

## 2. 当前 RPC 契约

```text
service.capabilities
project.create / project.import / project.open
blueprint.check / blueprint.save / blueprint.connection.check
generate.v2.preview / generate.v2.commit
build.run / build.doctor
```

能力响应包含：

```json
{
  "api_version": 2,
  "project_versions": [2],
  "v2_generate": true
}
```

`blueprint.check` 返回诊断、`resolved`、任务计划、语义摘要与输入指纹；失败只返回诊断，不改变工程文件。

## 3. 生成与保存

- `generate.v2.preview` 只读并返回待生成文件摘要。
- `generate.v2.commit` 校验输入指纹、产物路径和 operation id，使用临时文件原子替换，并在写入失败时恢复原字节。
- `blueprint.save` 对 `efw.json` 与可选 `layout.json` 做双 revision 校验，支持 journal、写锁、幂等 operation id 与失败恢复。
- 保存后的分析失败只返回 `analysis_error`，不撤销已经保存的模型或布局。

## 4. UI 边界

- v2 页面显示执行计划、诊断和交互式 v2 画布。
- 节点位置与模块视图保存在 `layout.json`；语义模型保存在 `efw.json`。
- 候选连线必须先经 `blueprint.connection.check`，只有通过后才能保存。
- UI 不复制编译器规则，也不通过失败回退到其他生成路径。

## 5. 已完成验证

- Studio、compiler、bridge、UI、类型生成与协议清单门禁通过。
- 服务能力清单与 Service dispatch、桌面白名单保持一致。
- 非 v2 工程在 open/check/generate/build 路径均得到 `UNSUPPORTED`。
- Host 侧 EFW 运行时测试与构建门禁独立执行；目标侧验证待具备硬件后进行。

## 6. 后续工作

- 前端交互与错误呈现继续优化。
- 补充 Host 侧生命周期、故障策略、停机重试和状态机语义测试。
- 保持本文件与实现同源，不重新引入已删除的兼容概念。
