# M3.5-d 规格收口记录：真实 TU 索引与 context.initial

日期：2026-11-19

本文件记录当前 v2 工程的源码索引和上下文初始化能力。

## 1. 当前目标

1. 使用真实构建上下文执行源码语义检查。
2. 通过 GCC 兼容工具链的 `-aux-info` 产生 verified 函数事实。
3. 记录结构体字段事实，验证 `context.initial` 的字段、类型和范围。
4. 工具链不可用或单个 TU 失败时诚实降级为 discovery，并提供 warning。

## 2. 构建上下文

构建上下文来自 v2 模型：

- `build.defines`
- `build.extra_include_roots`
- `platform.include_roots`
- 可选的 `platform.keil_project` 目标工程
- 工具链标识和目标参数

显式 defines 覆盖同名模型值。Keil 工程只作为当前 v2 平台的构建输入，不改变工程模型版本或生成路径。

## 3. 事实与降级

- 只有项目源码范围内、由编译器输出 `N[CF]` 标记的 aux 条目可升级为 verified。
- 记录字段预处理和解析成功时为 verified，否则保留 discovery。
- 单 TU 编译失败只影响该 TU，并产生 `toolchain-compile-error` warning。
- 工具链不可用产生 `tooling-missing` warning，不伪造 verified 事实。
- 同名字段或签名矛盾继续由索引诊断报告。

## 4. `context.initial`

只接受可验证的标量字段：

- 无记录事实：`context-initial-unverified`
- 字段不存在：`context-initial-field`
- 类型或范围不符：`context-initial-type`
- 记录、数组或嵌套字段：`context-initial-unsupported`

验证通过后 codegen 按结构体字段顺序生成稳定的 C 指定初始化；没有初始值时保持零初始化。

## 5. 文件与验证

实现位于 `efw_studio/source`、`efw_studio/compiler` 和生成器。测试覆盖 aux 解析、Keil XML、记录事实合并、字段冲突、初始化器格式、工具链降级和 v2 样本索引。compiler、Studio 和 gate 已通过。

本记录不描述已删除的模型分支、转换工具或旧命令。
