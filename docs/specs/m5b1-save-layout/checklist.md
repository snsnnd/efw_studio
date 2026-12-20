# M5-b1 当前验收清单

- [x] `layout.json` 具有闭合 schema 与生成类型。
- [x] 缺失布局返回空布局与空 revision。
- [x] 损坏布局返回 `layout_error`，局部非法内容返回 `layout_warnings`。
- [x] 布局问题不阻止语义检查与生成。
- [x] `blueprint.save` 双 revision 任一冲突时零写入。
- [x] operation id 支持重放与参数冲突。
- [x] 写锁、journal、原子替换、失败恢复和 blocked 状态完成。
- [x] 未知模型字段原样保留。
- [x] 保存后的分析错误不撤销文件。
- [x] v2 计划面板显示布局诊断。
- [x] Studio、bridge、UI、类型生成和 gate 全部通过。
- [ ] 补充目标侧验证（需要硬件）。
