# M5 任务收口清单

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m5-studio-v2/spec.md)

## T1 v2 工程门禁

- [x] 创建与导入直接生成 v2 模型。
- [x] 打开、检查、保存、连线校验、生成和构建统一要求 `version == 2`。
- [x] 非 v2 模型统一返回 `UNSUPPORTED`。
- [x] 能力清单只公开 `project_versions: [2]`。

## T2 v2 语义与生成

- [x] `blueprint.check` 返回 resolved graph、任务顺序、诊断和输入指纹。
- [x] 生成预览零写盘，提交校验指纹、产物路径与 operation id。
- [x] 生成提交具备原子写入、失败恢复、锁和幂等记录。
- [x] 失败不回退到其他生成路径。

## T3 布局与保存

- [x] `layout.json` 读取、校验、警告和 revision 契约完成。
- [x] `blueprint.save` 支持模型/布局双 revision、journal、写锁与恢复。
- [x] 未知模型字段原样保留；保存后的分析失败不撤销保存。

## T4 v2 画布

- [x] resolved graph 驱动画布节点、端口和连线。
- [x] 节点坐标与模块视图使用布局文件。
- [x] 连线先校验后保存；属性和绑定编辑通过统一保存路径。
- [x] 页面默认进入 v2 蓝图视图。

## T5 验证

- [x] 后端、compiler、bridge、UI、类型生成、协议和 gate 通过。
- [ ] 补充状态机、故障策略、停机重试和 App Runtime 的 Host 语义矩阵。
- [ ] 有硬件后补充目标侧长期运行与 HIL。
