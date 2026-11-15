---
spec: efw-studio-cli-v1
created_at: 2026-11-15
---

# 验收检查清单

## 组件目录

- [x] `efw/catalog/components.json` 覆盖 spec §3.2 的 20 个条目（8 HAL、5 sensor、1 actuator、6 algorithm）
- [x] 每个条目的 `emit.ops_type` / `type_const` / `ctx_type` 与库头文件一致（`tests/studio/test_catalog.py`）
- [x] 每个 `params[].maps_to` 在 `efw/include/efw/core/config.h` 中存在同名宏
- [x] 所有参数都标注 `scope`（`instance` / `config`）

## CLI

- [x] `new import ls show add rm bind set patch check gen diff build doctor catalog schema` 全部可调用
- [x] 退出码 0/1/2/3/4 与契约一致；未知子命令与缺必填参数为 2
- [x] `--json` 在子命令前后均生效，成功与失败都是 `{ok, ...}` 结构
- [x] 失败时 `efw.project.json` 字节不变（`test_cli.py` 用文件哈希断言）
- [x] `patch` 任一 op 失败整批回滚，且不出现在常用 `--help` 中
- [x] `add` 从 catalog 填默认参数；`bind` 保留已有 IO；`set` 三种形态互斥

## 校验

- [x] 结构 → 引用 → 语义 → 提示四层顺序执行，`errors` / `warnings` 按 `path` 排序
- [x] 契约错误码均有至少一个用例：`SCHEMA_VERSION`、`BAD_ID`、`DUPLICATE_ID`、`UNKNOWN_COMPONENT`、`UNKNOWN_IO`、`IO_REQUIRED`、`TOO_MANY_EXTRA`、`UNKNOWN_PARAM`、`SCOPE_MISMATCH`、`PARAM_TYPE`、`PARAM_RANGE`、`MODULE_DISABLED`、`CAPACITY_EXCEEDED`、`TARGET_UNSUPPORTED`、`SOURCE_MISSING`、`PARAM_IS_DEFAULT`、`HARDWARE_DRIFT`、`GENERATED_EXTRA_FILE`
- [x] `GENERATED_EXTRA_FILE` 由 `.efw-manifest` 计算，不猜文件名

## 生成

- [x] 两次 `gen` 产出字节一致（`test_generation_is_deterministic`）
- [x] 手改生成文件后 `gen --check` 退出 1 并指出文件名
- [x] 破坏 `USER CODE` 配对后 `gen` 退出 1，且磁盘无变化
- [x] 用户区内容在重新生成后保留
- [x] 模板中消失的区写入 `.efw-orphan` 并给 `USER_REGION_DROPPED`
- [x] CRLF 文件不产生伪差异
- [x] `--dry-run` 不写任何文件；`--check` / `--dry-run` 不写 `.efw-orphan`
- [x] `.efw-manifest` 驱动陈旧文件删除

## 构建与环境

- [x] 缺少 cmake / 编译器时报 `TOOLING` 且退出 3（Windows 侧无 C 编译器，已验证该分支）
- [x] `build` 的验收口径按 spec §13 执行：工具链可用时退出 0，否则报 `TOOLING`
- [x] 工具链可用路径已实测：WSL Ubuntu 22.04（gcc 11.4）对 `examples/line_car` 副本执行 `gen` + `build` 退出 0，产出 `build/efw_app`，`build/build.log` 记录 cmake/gcc 命令
- [x] `build` 在 `generated/CMakeLists.txt` 缺失时提示先 `efw gen`
- [x] `doctor --json` 输出 `{ok, checks[]}`，区分必需项与可选项

## 资源互斥

- [x] 8 个 HAL 条目声明 `resources`；同 `bus_id` 的 UART/TIM/ADC、同引脚的两个实例由 `check` 报 `RESOURCE_CONFLICT`

## 黄金样例与端到端

- [x] `examples/line_car` 的 `check`、`gen`、`gen --check` 退出 0
- [x] 样例只提交 `efw.project.json`、`Core/Src`，`generated/` 与 `build/` 不入版本控制
- [x] 端到端用例覆盖 `check → gen → gen --check → 用户区改写 → add/bind → 再生成` 全链路
- [x] `python -m unittest discover -s tests/studio -t .` 全绿（118 个用例）
