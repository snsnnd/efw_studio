# 06 CLI 与可视化工作流

[返回文档库](../README.md) · [上一章：服务与状态](05-service-and-project-state.md) · [下一章：开发与扩展](07-development-and-extension.md)

## 1. 环境准备

在仓库根目录执行。需要 Python ≥ 3.10、uv；可视化还需要 Node/npm。Host 构建另需 CMake 与 C11 编译器，真实目标另需对应工具链。

```bash
uv sync
npm install
uv run efw --help
```

安装依赖会写本地环境；不要把这些命令当只读检查。Windows、WSL 使用各自能访问的工程绝对路径，不能把 `D:/...` 当作 Linux CMake 的绝对路径；WSL 使用 `/mnt/d/...`。Python 服务在哪个环境运行，工程路径就必须在那个环境可解析。

`uv run efw` 等价的源码入口为 `uv run python -m efw_studio.cli`。不要求先启动可视化或 stdio 服务才能使用 CLI。

## 2. 路线 A：先验证空 Host 工程

目标目录必须不存在或为空，名称使用合法的小写标识符：

```bash
uv run efw init work/host_demo
uv run efw info work/host_demo
uv run efw check work/host_demo --json
uv run efw generate work/host_demo --preview --json
uv run efw generate work/host_demo --commit
uv run efw doctor work/host_demo
uv run efw build work/host_demo
uv run efw run work/host_demo --no-build --timeout 30
```

这是“工具与执行底座能否接通”的基础设施验收。空蓝图没有采样/控制功能，不应期待真实 LED 动作。

默认生成的 Host main 推进有限的确定性虚拟 tick 后退出，不是常驻服务器，也不是按墙钟精准仿真 MCU。

### `generate` 的三种模式

| 命令 | 输出 | 写生成文件？ |
| --- | --- | --- |
| `generate P` | dry-run 编译结果和产物清单 | 否 |
| `generate P --preview` | 可提交 token；JSON 模式包含文件内容/摘要 | 否 |
| `generate P --commit` | 重新预览/检查并提交，写 `efw.lock` | 是 |

自动化若要提交指定预览，应显式传 `--token` 与 `--operation-id`。不传 token 的 commit 会使用当次新预览，不是默认绑定到你之前看过的那份结果。

## 3. 路线 B：用已有 Host 业务示例建立理解

先把 `examples/blink_demo` 或 `examples/component_binding_demo` **复制到独立工作目录**，排除旧 `generated/`、`build/` 与可再生的 `.efw/index/` 缓存后，执行路线 A 的检查到运行步骤。**不要把 `.efw/` 整体当缓存删除**：`.efw/components/` 是工程组件事实源，操作/journal 记录还可能关系到未完成事务。不要在仓库原样例上反复提交生成，以免混入 golden 和用户修改。

对照阅读：

1. `efw.json`：Module、tick、custom 节点、绑定与连线。
2. `src/`：真实函数定义，参数和返回值如何映射端口。
3. `check --json`：任务顺序、诊断位置与指纹。
4. `generate --preview --json`：实际生成的 task、函数调用和数据槽位。
5. `generated/schedule.json`：执行顺序与周期，而不是只看卡片位置。
6. 运行输出：验证用户函数确实被调用，不只确认可执行文件存在。

`run` 默认先 build；已经明确完成本次输入对应构建时可用 `--no-build`。不要用 `--no-build` 掩盖生成物或源码已过期的问题。

Host 导出命令：

```bash
uv run efw export work/host_demo --output dist/host_demo.zip
```

当前 export 是固定目录打包，不能宣称已得到独立可重建的所有目标交付包：Host 仍需可用 EFW Runtime，导入 STM32 工程还存在遗漏外部源码/工程文件的问题，见审查清单。

## 4. 用 CLI 实际编辑工程

以下列目录、查看蓝图和 apply 命令可用于空工程；`search read_sensor` 与读取 `src/app.c` 则要求已经创建对应源码/函数，例如在路线 B 的示例副本中操作。空项目不包含这些业务文件。

```bash
uv run efw component list work/host_demo --json
uv run efw blueprint show work/host_demo --json
uv run efw blueprint apply work/host_demo --patch-file changes.json --operation-id bp-001 --json
uv run efw search work/host_demo read_sensor
uv run efw file read work/host_demo src/app.c --json
uv run efw operation list work/host_demo --json
```

最小 `changes.json` 示例，用于空工程：

```json
{
  "operations": [
    {"op": "insert_component", "id": "main", "type": "module"},
    {"op": "insert_component", "id": "tick", "type": "task.tick", "parent": "main"},
    {"op": "set_property", "id": "tick", "key": "period_ms", "value": 10}
  ]
}
```

稳定 ID 操作比自动化按数组下标改 JSON 更容易审计，但 apply 成功仍不等于完整图可生成。支持的操作及参数以 CLI 帮助、`blueprint_ops.py` 和协议为准。

写文件需 `--rev`，可以用 `--input`、`--content` 或 `--stdin`；与已有文件冲突时应先处理本地草稿，不盲目用最新磁盘 revision 重试旧内容。CLI 蓝图 save/apply 可显式传模型/布局 revision，自动化跨步骤编辑宜保存所读版本身份。

尚未有专用子命令的能力可通过 RPC 调用：

```bash
uv run efw rpc service.capabilities --params '{}'
```

注意 RPC 的进程成功与业务 `ok` 不是同一个判断。

## 5. 启动可视化

浏览器开发模式：

```bash
npm run dev
```

以 Vite 输出的地址为准。开发桥会启动 Python 服务并转发请求/事件；不是只提供静态页面。浏览器通常手工填写服务可访问的工程路径，原生目录对话框属于 Electron。

桌面模式：

```bash
npm start
```

先做 TypeScript/Vite build，再启动 Electron。需要当前系统可运行的 Electron 二进制和图形环境；WSL 能构建前端不代表它能启动 Windows 桌面壳。

## 6. 可视化中的推荐操作顺序

1. 欢迎页打开已有工程，或新建 Host 工程。
2. 左侧优先进入蓝图/组件树，在根图创建 Module，再进入模块子图。
3. 添加 `task.tick` 或 `task.init`，再添加所需执行组件。
4. 在源码文档中准备函数；检查器从模块 `source_dir` 的函数事实选择绑定，核对参数、返回值与上下文。
5. 拖输出端口到输入端口，或依次双击输出/输入完成连线；局部校验不要求整张图已经完整。
6. 按需修改显示名称和布局；用源码 ID 而不是显示名称理解生成符号。
7. 手动执行完整检查，定位节点、连线或源码诊断。
8. 打开生成工具，预览，确认，再提交。
9. 体检并构建；等待匹配 session 的结束事件，不把“构建已启动”当作成功。

工作台以画布为中心；生成详情、plan、fingerprint 和构建信息属于按需工具区域，问题/输出放在底部，不应持续占用画布。

UI 中 `efw.json`、`layout.json` 和 `generated/` 作为只读文档查看。蓝图由 BlueprintSession 负责编辑，源码由 TextDocuments 负责，避免同一个模型同时有两个相互覆盖的编辑所有者。

## 7. 保存、检查与会话

| 所有者 | 拥有的状态 |
| --- | --- |
| Store | 当前/最近工程、打开/关闭/重载生命周期 |
| TextDocuments | 源码 Tab、内存草稿、revision、逐文件保存队列和冲突 |
| BlueprintSession | 蓝图/布局、撤销重做、保存/操作队列、端口解析、检查/生成状态 |
| BuildSession | doctor、构建 session、日志、诊断、制品和发布状态 |

普通蓝图草稿采用约 1 秒停顿、最长约 5 秒的合并保存；语义编辑中的稳定操作还会走即时 apply 路径。不能把所有编辑都理解为“每次统一延迟一秒后保存”。

- 打开、普通保存和纯布局变化不自动完整检查。
- 源码/语义变化使旧检查结果过期，需手动重查。
- 显示名称、坐标/视图变化不改变执行语义。
- 执行 check/preview/commit/build 前会尝试保存相关草稿；保存冲突或等待时又发生语义编辑，会阻止这次命令继续使用旧输入。
- 工程切换/会话销毁后的延迟返回不得覆盖新工程。
- 最近工程有 localStorage 记录，但不能将内存源码/工坊草稿当成已经具备持久崩溃恢复。

布局保存与即时 apply 的交错目前有已发现的丢布局风险，详见审查章节；这不是建议通过恢复自动完整检查来解决的问题。

## 8. 同一系统，不代表入口按钮完全相同

| 操作 | CLI | 可视化 |
| --- | --- | --- |
| 模型/源码、组件目录、检查、生成、构建 | 已暴露 | 已暴露对应主要工作流 |
| Host run | 已暴露 | 运行菜单尚未接入实际运行 |
| 工程 export、生成操作记录、通用 RPC | 已暴露 | 没有同等完整的操作入口 |
| 目标 inspect | 已暴露 | 工具区展示目标状态 |
| G431 flash | 有显式授权入口 | 不应假定存在可用烧录按钮 |
| 完整图形调试/终端 | 没有通用完成路径 | 对应菜单禁用，不是隐藏的已实现功能 |

## 9. 自动化错误处理

- `0`：通常表示操作完成；**通用 RPC 即使业务返回 `ok:false` 也可能退出 0**，还要检查响应。
- `1`：检查、doctor、构建、目标操作等业务失败的常见返回。
- `2`：参数、文件/路径、冲突及已封装输入/子进程错误。
- `5`：未预期内部异常。
- `130`：Ctrl+C。
- Host `run` 正常结束时原样返回应用退出码，不限于上述集合。

`--json` 目前也不保证所有异常都输出结构化 JSON；自动化需要同时消费退出码、stdout 和 stderr，不应把 `0`/有 JSON 一律视为工程已验证。

## 代码与测试入口

- `efw_studio/cli.py:290`、`:312`、`:411`、`:650`、`:847`：检查、生成模式、运行、参数和错误处理。
- `ui/sessions/BlueprintSession.ts:66`、`:103`：保存参数与会话所有权。
- `ui/sessions/TextDocuments.tsx:18`：只读工程文档边界。
- `ui/pages/Editor.tsx:507`：实际菜单能力。
- `ui/components/ComponentWorkshop.tsx`、`ui/canvas/BindingEditor.tsx`：组件编辑与函数绑定。
- 回归：`tests/runtime/test_cli.py`、`tests/ui-v2-session.test.mjs`、`tests/ui-sessions.test.mjs`、`tests/ui-rpc.test.mjs`、`tests/ui-registry.test.mjs`；浏览器测试另见 `tests/ui*.test.mjs`。
