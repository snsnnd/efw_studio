# M5-b1 当前任务清单

对应规格：[spec.md](file:///d:/efw_studio/docs/specs/m5b1-save-layout/spec.md)

- [x] 布局 schema、TS/Python 类型和读取校验。
- [x] 缺失布局、损坏布局、过期节点和非法坐标的错误/警告契约。
- [x] `blueprint.save` 模型/布局双 revision 校验。
- [x] operation 记录、写锁、journal、原子替换和崩溃恢复。
- [x] 同 operation id 重放与参数冲突。
- [x] 保存失败恢复原字节，首次创建布局可删除。
- [x] 保存后分析失败不回滚已保存文件。
- [x] v2 计划面板展示布局错误与警告。
- [x] Studio、bridge、UI、类型生成和 gate 验证通过。
- [ ] 继续补充 EFW Host 运行时语义测试。
