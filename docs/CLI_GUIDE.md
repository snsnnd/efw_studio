# EFW Studio CLI 从零开发指南

> 系统关系、分层用法和已知限制见 [项目文档库](README.md)；完整操作旅程见 [CLI 与可视化工作流](handbook/06-cli-and-visual-workflows.md)。本指南以源码工作区为准，参数以子命令帮助为准。

## 定位

EFW Studio 有三个层次：

1. `efw/`：C11 嵌入式 Runtime，负责生命周期、模块、调度、IO、设备、算法和 Host 平台。
2. `efw_studio/`：Python Service/compiler，负责 v2 蓝图、注册表、源码索引、诊断、执行计划和 C 代码生成。
3. CLI/可视化：两者都调用同一套 Service/compiler；CLI 适合自动化和 agent，可视化适合画布编辑。

不要直接修改 `generated/`。它属于生成器；用户代码放在 `src/` 或 `board/`。

仓库开发环境的命令入口是 `uv run efw`；如果没有安装项目脚本，也可使用等价的 `uv run python -m efw_studio.cli`。

## 最短 Host 闭环

```bash
uv run efw init work/demo
uv run efw info work/demo
uv run efw check work/demo
uv run efw generate work/demo --commit
uv run efw doctor work/demo
uv run efw build work/demo
uv run efw run work/demo
uv run efw export work/demo --output dist/demo.zip
```

`generate` 默认是 dry-run 编译，仅列产物清单；`generate --preview --json` 返回文件内容和可提交 token；只有 `--commit` 才写入 `generated/` 和 `efw.lock`。空项目闭环只验证工具链，不表示已有传感器或 LED 业务；默认 Host main 推进有限虚拟 tick 后退出。

## 蓝图概念

- `components[]`：组件实例；`module` 是根图结构件。
- `task.tick` / `task.init`：模块执行入口。
- `sensor.custom`、`processor.custom`、`actuator.custom`：绑定用户 C 函数的适配件。
- `event` 连线：执行顺序和控制令牌。
- `data` 连线：有类型的数据槽位。
- `parent`：组件所属 module；根图通常只放 module 和 topic。
- `bindings`：组件与 C 函数的显式绑定，函数必须在源码索引中存在且签名匹配。
- `layout.json`：只保存坐标和视图，不参与语义生成。

## 建议建模顺序

1. 创建 module；
2. 创建 task.tick；
3. 在 module 内添加 sensor/processor/actuator 或算法节点；
4. 准备 `src/<module>/` 下的 C 函数；
5. 添加 `bindings`；
6. 先连 event，再连 data；
7. `check` 修复所有 error；
8. `generate --commit`；
9. `doctor`；
10. `build` 和 `run`。

## 常用命令

```bash
# 查看工程事实、源码、函数和能力
efw info <project>

# 检查蓝图并输出 JSON 诊断
efw check <project> --json

# 查看/保存完整蓝图 JSON
efw blueprint show <project>
efw blueprint save <project> --model model.json

# 使用稳定 ID 操作修改蓝图（推荐 AI 使用）
efw blueprint apply <project> --patch-file changes.json --operation-id bp-001

# 查看组件注册表
efw component list <project>

# 读写源码和搜索
efw file read <project> src/app.c
efw file write <project> src/app.c --input app.c --rev <revision>
efw search <project> read_sensor

# 构建、运行和导出
efw build <project>
efw run <project> --timeout 30
efw export <project> --output demo.zip

# 查看生成操作记录
efw operation list <project>
efw operation get <project> <operation-id>

# 直接调用任意 Service/RPC 方法，用于尚未有专用命令的能力
efw rpc service.capabilities --params '{}'
```

上面的命令是 AI 完成项目闭环的核心接口；`capabilities`、`rpc`、`blueprint resolve` 和 `connection-check` 属于高级/调试接口，不是常规开发必需。

`blueprint apply` 使用稳定组件 ID，不接受任意 Python/JavaScript，也不会直接修改 `generated/`。例如 `changes.json` 可以是：

```json
{
  "operations": [
    {"op": "insert_component", "id": "main", "type": "module"},
    {"op": "insert_component", "id": "tick", "type": "task.tick", "parent": "main"},
    {"op": "set_property", "id": "tick", "key": "period_ms", "value": 10}
  ]
}
```

支持的操作包括：`insert_component`、`remove_component`、`insert_link`、`remove_link`、`set_property`、`set_label`、`set_binding` 和 `move_node`。操作完成后仍需执行 `check`。

## 错误处理

- 退出码 `0`：通常表示操作完成；通用 `rpc` 即使业务结果 `ok:false` 也可能退出 0，须检查响应；
- 退出码 `1`：检查、doctor、build 或目标操作等业务失败的常见返回；
- 退出码 `2`：参数、路径、冲突或已封装输入/子进程错误；
- 退出码 `5`：未预期内部异常；`130`：Ctrl+C；
- Host `run` 正常结束时原样返回应用退出码，并不限于 0/1/2。

`--json` 当前不保证所有异常都以 JSON 输出，自动化需同时处理 stderr 和退出码。

生成物可信度由 `efw.lock` 保证。模型、用户源码、组件注册表、EFW Runtime 或 generated 文件变化后，应重新检查和生成。

## 平台边界

- Host：Studio/CLI 可以检查、生成、CMake 构建和运行。CLI 另有 export；当前包仍需可用 EFW Runtime，不能视为完全独立交付。导入 STM32/G431 工程的 export 还存在遗漏外部工程文件的问题，见 [审查 R02](handbook/08-review-and-roadmap.md#r02--p1--导出包遗漏导入-stm32-工程的必要文件)。
- STM32/Keil：当前支持导入、源码索引、蓝图生成和工具链体检；最终 Keil 构建仍在 Keil 中完成。
- G431 standalone 工程首次使用 `efw project import examples/stm32_g431_cmd_demo`；导入只在工程根目录新增 `efw.json`，不修改 `.ioc`、`Core/`、`Drivers/` 或 Makefile。导入结果声明 `stm32g431rbtx`、`g431_gnu_make` 和 `external_project=true`。
- G431 external build 不要求 Studio `generated/` 或 `efw.lock`，但这不代表蓝图生成完成；它只表示 Studio 按 G431 Provider 编排现有 Make 工程。
- G431：可使用 `target inspect`、`target flash-plan` 和 `target debug-plan` 查看本机工具、设备、Artifact 和 provenance；这些命令不会自动构建或烧录。
- G431 普通构建成功不等于 release verified。Artifact 只有与只读的 protected `examples/stm32_g431_cmd_demo/release.sha256` 完全匹配时，才具备 `verified` 状态；不匹配的 fresh build 只能标记为 `candidate`。
- `target flash` 必须显式提供 `--allow-destructive --reason "..."`；candidate 镜像还必须额外提供 `--allow-unmanifested --reason "..."`，且不会修改 `release.sha256`。
- protected manifest gate 在 pyOCD 探针检查之前执行；没有匹配 manifest、工具或探针时返回明确的 blocked 状态，不会伪造硬件通过。
