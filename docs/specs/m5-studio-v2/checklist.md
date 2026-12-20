# M5 当前验收清单

- [x] 能力清单只声明 API v2 与 `project_versions: [2]`。
- [x] 工程创建、导入、打开和生成路径统一使用 v2 模型。
- [x] 非 v2 模型在服务边界返回 `UNSUPPORTED`，不写盘、不转换、不回退。
- [x] `blueprint.check` 返回 resolved graph、任务计划、诊断和输入指纹。
- [x] 生成预览零写盘；提交具备指纹校验、路径校验、锁、回滚和 operation 幂等。
- [x] `blueprint.save` 支持模型/布局双 revision、journal、恢复和分析错误返回。
- [x] v2 画布使用 resolved 端口，布局持久化，连线先校验再保存。
- [x] Service dispatch、桌面白名单与协议清单一致。
- [x] 后端、compiler、bridge、UI、类型生成和 gate 通过。
- [ ] 补充 EFW Host 运行时语义测试。
- [ ] 有硬件后验证目标侧长期运行与 HIL。
