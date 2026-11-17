# M3.5-d 验收清单

- [x] `toolchain.py` 只把项目内、`N[CF]` 标记的 aux 条目升级为 verified；`void (*callback)(int)` 之类声明不被误判为函数。
- [x] 返回值顶层限定符（如 `__NO_RETURN` 展开的 `volatile void`）规范化后，声明与定义不再误报 `ambiguous-signature`。
- [x] v2 `build.*`、`platform.include_roots` 与 v1 Keil `.uvprojx` 都能生成有效构建上下文；`--define` 覆盖生效。
- [x] `component_binding_demo` 的 3 个函数为 verified；`zhixianxunji` 3 个 TU 完整索引，`binding-unverified` 归零。
- [x] `SensorContext` 字段事实为 verified（`scale/last_value: f32`）；只有预处理+解析成功才 verified。
- [x] `context.initial` 按字段事实校验存在性、标量类型与整数范围；未知字段、布尔/整数类型错误、嵌套记录分别报预期 reason。
- [x] codegen 生成 C99 指定初始化，字段顺序稳定。
- [x] 迁移器把 `first_record_pointer` 的 `scale` 转为 `context.initial.scale` 并 warn `prop-to-context-initial`；无 context 时仍报 `prop-unsupported`。
- [x] 单 TU 失败 warn `toolchain-compile-error`、无工具链 warn `tooling-missing`，均不阻断其他 TU，也没有把 fallback 升级为 verified。
- [x] 盘点：`zhixianxunji` 19 → 3（均为预期 `context-accessor-required`）；`component_binding_demo` 显式 context 参数时 6 → 2（`unknown-port`）。
- [x] `tools\gate.py` 全部 PASS：tests/studio、tests/legacy、tests/compiler、tests/runtime、gen-types、catalog、golden。
- [x] 未修改 `examples/**`、`efw/**`、`efw_studio/service.py`、前端与用户未提交文件。
