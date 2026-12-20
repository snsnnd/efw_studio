# EFW Studio 架构文档

> 版本：0.2（v2 蓝图、编译器与生成）
> 2026-11-23 补充：现行系统全貌、用法与审查结论请从 [文档库](README.md) 进入；本文保留跨阶段设计细节，不作为所有目标能力已实现的承诺。
> 配套文档：`docs/designs/blueprint-v2.md`（蓝图 v2 契约）、`schemas/`（结构定义）
> 本文回答三个问题：**系统由哪些部分组成、数据如何流动、哪些规则是不可动摇的。**

---

## 1. 定位与范围

为嵌入式 C 应用做的**本地优先最小编辑器**：打开 EFW 项目 → 浏览/编辑 `efw.json` 与 `src/`、`board/` 下的 C/H 源码 → 保存（带冲突保护）→ 查看诊断。

界面采用活动栏 / 资源管理器 / Tab 编辑器 / 底部面板 / 状态栏布局。当前支持蓝图编辑、显式语义检查、生成预览/提交与 Host CMake 构建；CLI 还提供 Host 运行与工程导出。通用 STM32/Keil 最终构建仍在外部工程完成，G431 standalone 则有专用 Make Build Provider；后者不代表蓝图生成或所有 STM32 目标已经闭环。图形调试与通用目标运行仍受限，详见 [目标平台](handbook/03-target-platform.md)。

## 2. 技术选型（已定）

| 层 | 选型 | 理由 |
| --- | --- | --- |
| 界面 | React 19 + Vite 7 + TypeScript（strict） | 与参考实现同栈，模式可复用 |
| 编辑器 | Monaco Editor（`@monaco-editor/react`） | 本地打包 worker，不访问 CDN |
| 桌面宿主 | Electron | 窗口、目录对话框、拉起 Python 服务、IPC |
| 本地后端 | Python 3.10+（`uv run` 管理，`pycparser` 负责 C 声明索引） | 唯一权威：项目、文件、revision、诊断 |
| UI↔服务协议 | stdio JSON Lines | 传输无关：开发桥（HTTP/SSE）与 Electron（IPC）都只是它的外衣 |

**不做 Code-OSS / VS Code Extension**：只需要编辑器，不需要 Extension Host 与完整 IDE 能力。协议是纯 JSON Lines，将来若接 Extension 生态，Service 与协议可原样复用。

## 3. 系统总览

```text
┌───────────────────────────── 窗口 ─────────────────────────────┐
│  UI（React + Monaco）                                          │
│  ┌──────────┐   ┌──────────────────────────────────────────┐  │
│  │ store    │   │ Editor：Tab / 资源管理器 / Problems / 输出 │  │
│  └────┬─────┘   └──────────────────────────────────────────┘  │
│       │ call() / onEvent()（唯一入口，rpc.ts）                 │
└───────┼────────────────────────────────────────────────────────┘
        │  二选一，UI 无感知
   ┌────┴─────────────────────┐
   │ 开发桥 tools/bridge.mjs  │  Electron 主进程 desktop/main.mjs
   │ Vite 中间件               │  ipcMain.handle 白名单
   │ POST /rpc → stdio        │  IPC → stdio
   │ GET  /events → SSE       │  事件 → webContents.send
   └────────────┬─────────────┘  └──────────────┬───────────────┘
                └───────────────┬───────────────┘
                     stdio JSON Lines
┌───────────────────────────────▼───────────────────────────────┐
│  Python Service（stdio 进程，依赖见 pyproject.toml）                        │
│  server.py 行循环 + id 配对                                    │
│  service.py 方法白名单调度                                     │
│  project.py 项目 CRUD / 文件读写 / revision / analyze          │
│  fsutil.py safe_path / atomic_write / digest / ServiceError   │
└───────────────────────────────┬───────────────────────────────┘
                                │ 只读 + 原子写
                          EFW 项目目录
                     efw.json, src/*.c|h, board/*.c|h
```

**核心原则**

1. **UI 通过 Python 业务层访问工程事实**：文件内容、revision 和业务诊断从公共 project/compiler/studio 能力产生。React 不直接读磁盘，不自行推导执行语义；CLI 可直接调用同一公共模块或 Service，不要求所有本地调用先经过 stdio。
2. **协议与传输解耦**：`rpc.ts` 是唯一通信入口，浏览器走 `/rpc`+`/events`，Electron 走 IPC；两边传输层实现同一份语义（id 配对、超时、事件转发），界面代码零改动。
3. **白名单而非黑名单**：方法表（Service 调度表、Electron `ipcMain.handle`）只列允许的方法，未知方法一律拒绝。
4. **安全默认**：路径一律过 `safe_path`，写盘一律原子替换，保存一律先比对 revision。

## 4. 协议设计（stdio JSON Lines）

### 4.1 传输规则

- 服务进程：`uv run python -m efw_studio.server`，从 stdin 逐行读请求，往 stdout 逐行写响应。
- 请求：`{"id": <seq>, "method": "project.open", "params": {...}}`
- 响应：`{"id": <seq>, "result": {...}}` 或 `{"id": <seq>, "error": {"code": "...", "message": "..."}}`
- **stdout 只许输出协议行**；日志一律 stderr（启动时打一行 `efw studio service ready` 到 stderr 即可）。
- 传输层对无法 JSON 解析的行：写 stderr 并丢弃，但**绝不能让某个 id 的响应因此丢失而无人配对**——id 配对表只按 `id` 命中，污染行不占用 id。
- `id` 由桥接层（开发桥 / 主进程）生成并单调递增；前端不关心 id。
- 事件行（无 `id`，带 `event` 字段）：转发给 SSE 客户端 / 所有窗口。构建使用 `build.*`，源码索引使用 `index.start`、`index.updated`、`index.error`。

### 4.2 方法表（当前 Service）

> 方法清单和参数形状由 `efw_studio/protocol.py` 定义，`tools/gen_protocol.py` 生成根目录 `protocol.json`（含 `methods` 与 `signatures`）；Service 调度表、Electron 白名单和 RPC 参数校验都读取同一份定义，并由门禁校验同步。下表是核心方法摘要，不是完整清单；还包括 component、blueprint.resolve/apply 和 target 系列，完整边界见 [服务与工程状态](handbook/05-service-and-project-state.md)。

| 方法 | 参数 | 结果 |
| --- | --- | --- |
| `project.create` | `path`（绝对路径）, `name` | 在空目录建蓝图 v2 `efw.json`（`{"version":2,"name":...,"tick_ms":1,"platform":{"kind":"host","profile":"host_default"},"components":[],"links":[]}`）+ 空 `src/`、`board/`；返回 `project.open` 同构结果 |
| `project.import` | `path` | 接受 STM32 工程目录、`.ioc` 或 `.uvprojx`；原地新增 `efw.json`，记录 CubeMX/Keil 元数据、源码根目录和头文件搜索路径，不复制或改写原工程文件；已有 `efw.json` → `CONFLICT` |
| `project.open` | `path` | `{path, name, model, layout, layout_revision, layout_error, layout_warnings, capabilities, revision, files, directories, functions, types, index, platform?}`；仅接受蓝图 v2，v1 返回 `UNSUPPORTED`；`layout` 不参与检查/生成；普通项目扫描 `src/`、`board/`，导入项目按 `platform.source_roots` 扫描；`functions` 默认只扫描导入项目的 `Core`/自定义目录，排除 HAL/启动库目录，并包含 `@efw.property` 的源码当前值；`types` 是命名 `struct`/`union` 字段的源码事实索引；`index.fresh=false` 表示后台正在刷新 `pending` 文件 |
| `project.ensure_dir` | `path`, `name` | 在 `src/` 或 `board/` 下创建源码目录，返回 `{name, directories}`；模块卡片使用 `src/<module_id>/` 作为自己的函数作用域 |
| `project.search` | `path`, `query`, `regex?`, `case_sensitive?` | `{files: [{name, matches: [{line, col, len, text}]}], total, truncated}`；范围 = `efw.json` + `src/`、`board/` 全部源码，逐行匹配；默认大小写不敏感的字面量搜索；单文件 50 条、全项目 500 条封顶（`truncated` 标记） |
| `service.capabilities` | `{}` | `{api_version:2, project_versions:[2], v2_generate, methods}`；供 UI 能力探测 |
| `blueprint.check` | `path` | 仅 v2：`{ok, input_fingerprint, semantic_hash, diagnostics, resolved, plan}`；无写盘 |
| `blueprint.save` | `path`, `operation_id`, `model`, `layout?`, `revisions` | 双文件 revision 校验与 journal 事务；允许未完成草稿，保留未知字段；返回保存确认与新 revision，不自动进行完整语义检查 |
| `blueprint.connection.check` | `path`, `from_node`, `from_port`, `to_node`, `to_port`, `channel?`, `model?`, `id?` | 仅 v2：候选连线经编辑期局部解析校验；返回 `{ok, channel, link, from, to, diagnostics}`，不要求全图语义完整，不写盘 |
| `generate.v2.preview` | `path` | v2 编译预览：`{ok, token, files:[{name,sha256,content}], diagnostics}`；失败零文件零 token |
| `generate.v2.commit` | `path`, `token`, `operation_id` | 重新编译并校验 token 后原子写入 `generated/`；`.efw/generations/` 幂等记录，失败恢复旧字节 |
| `build.run` | `path` | `{session}` 立即返回；按已解析 Target Backend 编排 Host CMake 或专用 G431 Make 构建，过程通过 `build.start/log/stage/diagnostics/done` 事件报告，诊断携带工程路径与会话身份。Host 管理生成物时检查 `efw.lock`、输入指纹和产物摘要；G431 `external_project=true` 路径由外部工程拥有构建输入，不要求蓝图生成物。通用 Keil 后端不执行最终构建。构建成功与 release eligibility、硬件验证是不同结论，见 [目标平台](handbook/03-target-platform.md) |
| `build.doctor` | `path` | 不写盘的构建体检：模型版本、backend、cmake/编译器、EFW 源码、`efw.lock`/生成物指纹，以及 STM32 的 UV4、armclang/AC6、Target、DFP、Keil 源文件与 include 接入；返回 `{ok, platform{project_file,target,compiler}, tools{uv4,armclang,keil_packs}, checks, diagnostics}` |
| `file.read` | `path`, `name` | `{name, content, revision}`；`revision = sha256(content)[:12]` |
| `file.write` | `path`, `name`, `content`, `rev` | 三态：目标不存在且 `rev==''` → 创建；`rev` 匹配磁盘 → 原子覆盖；否则 `CONFLICT`。返回同 `file.read` |

### 4.3 错误码（前端据此分支）

| code | 含义 | 前端行为 |
| --- | --- | --- |
| `BAD_PATH` | 路径不合法 / 越界 | 输出面板 + 全局错误条 |
| `BAD_NAME` | 文件名不合法 | 同上 |
| `NOT_FOUND` | 项目或文件不存在 | 同上，提示刷新 |
| `NOT_EMPTY` | 创建项目时目录非空 | 同上 |
| `BAD_MODEL` | `efw.json` 内容不是对象等 | 同上 |
| `CONFLICT` | revision 不匹配（外部修改）或目标已存在 | **保留草稿**，输出面板提示，用户决定载入磁盘还是手动合并；绝不静默覆盖 |
| `TEMPLATE` | 模板 BEGIN/END 标记损坏 | 拒绝保存并提示 |
| `BAD_METHOD` | 未知方法 | 输出面板（属开发期错误） |
| `BAD_PARAMS` | 参数缺失/类型错 | 输出面板 |
| `UNSUPPORTED` | v1 工程或当前不支持的平台/构建后端 | 提示仅支持蓝图 v2；不回退 legacy |
| `TRANSACTION_PENDING` | 项目写事务未完成或写锁被占用 | 保留草稿，提示用新 operation_id 重试；需人工处理 stale lock |
| `TOOLING` | 本机缺构建工具链（如 cmake） | 输出面板提示安装办法 |
| `INTERNAL` | 未预期异常（栈已写 stderr） | 输出面板 |

message 必须中文、可读、可行动（例：`src/app.c 已被外部修改。先复制需要保留的修改，再载入磁盘版本。`）。

## 5. Python Service 模块划分

```text
efw_studio/
  fsutil.py     边界与工具：ServiceError、digest、json_text、safe_path、
                atomic_write、canonical_hash
  project.py    项目业务：create_project / open_project / search /
                ensure_directory / read_file / write_file / 源码索引
  project_session.py 项目只读快照：源码/工具链事实 → ProjectSnapshot
  protocol.py   Service 方法清单（protocol.json 的唯一来源）
  build.py      Host 构建体检与 cmake/gcc/msvc/linker 诊断解析
  compiler/     v2 蓝图编译：schema → resolve → schedule → codegen
  source/       源码快照、C 声明索引与工具链上下文
  studio/       v2 适配层、layout、事务与生成
  service.py    方法白名单调度表 dispatch(method, params)
  server.py     stdio 行循环：解析 → dispatch → 发响应；stdout 只出协议行
```

依赖方向单向：`server → service → project_session / compiler / studio → source → fsutil`；`project.py` 负责文件与项目状态，`project_session.py` 负责编译快照，`fsutil` 不依赖任何人。

各模块职责边界：

- **fsutil**：只回答“这个路径能不能碰、这个内容指纹是什么、怎么写盘不会写一半”。`safe_path` 拒绝空路径、反斜杠、绝对路径、空段、`.`/`..`；逐段检查符号链接；resolve 后必须仍在项目根内。`atomic_write` = `tempfile.mkstemp` + `os.replace`（先 fsync）。
- **project**：只回答“这个项目的状态是什么、这次写入合不合法”。校验 `efw.json` 基础结构、`name` 命名（`^[a-z][a-z0-9_]{0,23}$`，它进入生成的 C 标识符）、文件白名单（`efw.json` + `src|board` 下 `.c/.h`）、模板标记成对，并维护源码索引；v2 语义校验交给 `compiler/`。
- **service**：只做分发，不含业务逻辑；未知方法 `BAD_METHOD`，`TypeError` 归 `BAD_PARAMS`。
- **server**：单线程行循环；任何异常都必须变成带 id 的 error 响应，**服务不能因单个请求崩溃**；`INTERNAL` 时 traceback 写 stderr。

## 6. 数据安全规则（不可动摇）

### 6.1 `efw.json` 基础校验

- 顶层必须是对象 → 否则 `BAD_MODEL`
- `version` 必须等于 `2` → 否则 `UNSUPPORTED`
- `name` 必须匹配 `^[a-z][a-z0-9_]{0,23}$` → 否则 `BAD_NAME`
- 语义字段（components/links/platform）由 `compiler` 的 schema/resolve 阶段校验，诊断带 JSON pointer 与节点/连线定位。
- `ok` = 无 `error` 级诊断；`input_fingerprint` = 规范化模型与源码事实的 sha256。

### 6.2 文件 revision 与保存三态

- `revision = sha256(content)[:12]`（对 UTF-8 字节）。
- 保存三态：
  1. 新文件：`rev == ''` 且目标不存在 → 创建；
  2. 正常：`rev` == 磁盘内容摘要 → 原子覆盖；
  3. 冲突：其余一切（含 `rev==''` 但目标已存在）→ `CONFLICT`。
- **绝不静默覆盖用户文件**。前端遇 `CONFLICT`：编辑器草稿原样保留，输出面板给出可行动提示。
- 写盘必须 `tempfile + os.replace`，中途断电/崩溃不会留下半个文件。

### 6.3 源码模板标记

- 规则与参考实现 `ui/template.ts` 完全一致（**同一套规则，前后端各实现一份，规则文档化**）：
  - 函数体位于 `/* EFW USER BEGIN <name> */` 与 `/* EFW USER END <name> */` 之间；
  - 标记外是工具维护的固定结构，标记名 `[a-z][a-z0-9_]{0,63}`；
  - 标记必须成对、顺序正确、名字不重复、块内不能再出现 `EFW USER`；
  - 完全没有标记的文件视为整体可编辑（`fixed = null`）。
- 分工：
  - **后端** `file.write` 只做最小检查：BEGIN/END 必须成对，否则 `TEMPLATE`（兜底，防绕过 UI 直接调协议）。
  - **前端** `SourceEditor` 做完整锁定：标记外区域只读（按键/粘贴拦截 + 装饰高亮），未保存内容里固定结构一旦变化立即触发 Monaco undo 并提示。

### 6.4 路径安全

- 一切文件操作（读、写、建）先过 `safe_path`，只允许编辑 `efw.json` 与 `src/`、`board/` 下的 `.c/.h`。
- 项目根取 `path` 的 `expanduser().resolve()`；若指向 `efw.json` 文件本身，取其父目录。

### 6.5 React 状态边界

- `store.tsx` 只管项目生命周期：`project / busy / error / open / create / closeProject / reload / recent`（recent 存 localStorage，最多 6 条，恢复 `lastProject`）。
- 草稿、Tab、底部面板、诊断结果都是 `Editor` 组件的**局部状态**——它们是 UI 概念，不是项目状态。
- 连续异步操作（打开后立刻 analyze）用 promise 链串行化，避免竞态。

### 6.6 C 函数签名扫描（analyze 的第二组规则）

- 扫描 `src/`、`board/` 下全部 `.c/.h`；先剔除注释与预处理行（保持换行结构，行号与原文件一致）。
- 首选 `efw_studio/c_parser.py` 的 `pycparser` AST：识别顶层函数声明/定义、参数名与参数类型，并保留源码行号。
- 遇到编译器扩展、生成头文件或超出轻量 AST 子集的源码时，单文件回退到正则级 `_iter_signatures`；回退不伪造结构体元数据。
- 签名 = 归一化（返回类型, 参数类型列表）：去参数名、去存储限定符（static/extern/inline/register）、空白与 `*` 归一；声明与定义两侧同规则，保证可比。
- 诊断（全部 error，带 `file`/`line`，`at` 为 `<文件>:<行>`）：
  - 声明无实现：定位在声明处；
  - 定义与声明签名不一致：定位在定义处，message 注明差异（返回类型/参数列表）；
  - 重复定义：定位在第二处。
- `static` 函数无需声明，不告警；无法解析的形态（函数指针参数、目标编译器专用扩展等）由 AST 后端回退，不误报。

### 6.7 生成与 generated/ 所有权

- **`generated/` 归工具、`src/`/`board/` 归用户**：`file.write` 一律拒绝 `generated/` 下路径（`BAD_NAME`）；`file.read` 允许读（UI 只读展示，Monaco readOnly）。
- 生成走**两阶段**：`generate.preview` 只算内容 + token（= 内容摘要），`generate.commit` 校验 token 后才落盘；两次预览之间源码/模型变化 → token 失效 → `CONFLICT`。
- 写入一律 `atomic_write`；`open_project` 额外返回 `generated: string[]` 供资源管理器展示。

### 6.8 蓝图模型 schema v2

`efw.json` 只接受 `version: 2`；旧版 v1 在 `project.open` 阶段直接返回 `UNSUPPORTED`，Studio 不读取、不转换、不回退。

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| `version` | `2` | 其他值一律拒绝 |
| `name` | string | `^[a-z][a-z0-9_]{0,23}$`，进入生成的 C 标识符 |
| `tick_ms` | int ≥1 | 基础节拍（毫秒） |
| `platform` | object | `kind`、`profile`、源码/头文件根目录与工具链元数据 |
| `components[]` | `{id, type, label?, parent?, source_dir?, props?, ports?, bindings?, context?, init_after?}` | 类型与端口契约来自 `component_registry/`；函数绑定写在 `bindings` |
| `links[]` | `{id, kind, channel, from, to, read?, priority?}` | `from`/`to` 为 `{node, port}`；端口方向、channel、value_type 与层级由编译器 `resolve` 校验 |

- 组件 id 与 link id 由 UI/事务层生成并保持稳定；`layout.json` 只保存坐标与视图，不参与检查/生成。

### 6.9 Target Platform provenance 与烧录边界

- 构建进程返回成功只表示编译命令完成；G431 的 `release_eligible` 还必须由 ELF/BIN/HEX 与只读 protected `release.sha256` 的比较决定。
- G431 Provider 输出 source fingerprint、Artifact size/SHA-256、manifest comparison 和 `verified`/`candidate` 状态；`candidate` 不能被当作 release。
- `target.flash.plan`/`target.flash` 在 pyOCD 探针发现之前执行 release gate。manifest 缺失、无效或不匹配时直接 `blocked`，不会访问硬件。
- Flash 仍要求显式 destructive authorization；candidate 镜像还需要独立的 `allow_unmanifested` 和非空 reason。任何审计或构建路径都不自动修改 `release.sha256`。
- provenance/audit 是软件证据，不能替代 G431 的 SWD readback、UART capture 或其他 HIL 证据。
- standalone external project 通过 `external_project=true` 声明由 CubeMX/Makefile 拥有源码和构建边界；Studio 可编排其 Provider，但不要求生成 `generated/`、`efw.lock` 或修改 `.ioc`/vendor 输出。
- G431 standalone 使用 EFW 的目标资源 profile：Scheduler 默认保留 4 个静态任务槽位；普通镜像注册 1 个任务，watchdog 测试镜像注册 2 个任务，LCD 诊断镜像注册 3 个任务，LiteTune 路径不注册普通 Console 任务。G431 profile 同时将 HAL 注册表设为 4 个槽位、依赖边池设为 8 条；`EFW_ERROR_HISTORY_SIZE` 暂保持通用默认 4，只有审计矩阵验证了 2 条历史在软件上可链接，尚未证明它满足现场诊断留存需求。显式 `EFW_MAX_*` 定义仍可覆盖，其他平台默认容量不变。
- G431 RAM 审计使用 `tools/audit_g431_ram.py` 的隔离矩阵：每个容量变体写入独立 `.audit/g431-ram/<case>/`，只通过命令行 `DEFINES` 覆盖 EFW 容量，不改动 CubeMX/Core/Drivers、Makefile 或 `release.sha256`。矩阵同时编译普通、watchdog、LCD 和 LiteTune 软件镜像，并在运行前检查 3 个 HAL 注册点与各变体的任务注册契约；报告同时记录 Makefile 使用的经典 `arm-none-eabi-size` `data+bss` gate、section 级 `.data + .bss`、`.noinit`、`_end` 到 `_estack` 的静态间隙及最终链接 RAM 符号。GNU `size` 的经典 `bss` 汇总会包含 linker `.noinit` NOLOAD 段；可选的 `--min-physical-stack-gap` 只检查物理 linker 间隙，不代表运行时栈高水位。
- EFW host 的 `efw_scheduler_capacity_test` 与 `efw_dependency_test` 覆盖静态池满容量后的 `EFW_ERR_FULL` 边界；它们证明拒绝越界注册，但不替代目标板运行时的栈高水位测量。
- 当前普通 G431 镜像的 Makefile RAM gate 为 `5980 B / 8192 B`；section 级 `.data + .bss + .noinit` 静态占用为 `5972 B`，链接器 `_end` 到 `_estack` 尚有 `26792 B`。经典 gate、section 统计和物理 RAM 间隙分别表示不同层次的证据，不得混为一个“可用栈”结论。
- 语义检查、调度排序与代码生成统一走 `efw_studio/compiler`；Studio 不再有第二套模型读取器或生成器。

### 6.9 架构图：components + links（Qt 方案的组件模型）

端口契约的完整定义见 [`PORT_PROTOCOL.md`](PORT_PROTOCOL.md)。蓝图实现只允许使用该文档定义的 `channel` 与 `value_type`，不再把 `data/event` 当作完整类型协议。

照 studio 的 Qt 实现的表达形式（组件描述符驱动的节点图画布）：

- **`components[]`**：`{id, type, label?, parent?, source_dir?, props?, ports?, bindings?, context?, init_after?}`——语义组件实例；`type` 必须在**唯一组件注册表**（`component_registry/`）中，类别照 Qt 方案：系统结构 / 输入设备（hal.gpio_in、sensor.custom、sensor.imu、sensor.encoder、input.command）/ 处理逻辑（processor.custom、control.line、task.init、task.tick、logic.if）/ 输出设备（actuator.custom、actuator.motor、ui.display、ui.service）/ 通信（event.publisher、event.subscriber、event.topic、telemetry.command、telemetry.publish）/ 状态机（state.state、state.branch）。`parent` 指向 module 时组件属于该模块子蓝图；初始化入口和周期任务应放在拥有其执行链的 module 内，模块卡片只通过派生 event 槽位与上层连接；状态节点的 `machine` 属性标识所属状态组，状态节点仍在所属画布同层显示；module 的 `source_dir` 默认是 `src/<module_id>/`，创建模块时同步创建该目录；导入工程也可使用 `platform.scan_roots` 下的源码目录，例如 `Core/Src`；坐标保存在 `layout.json`。源码函数通过组件 `bindings.init/run/stop` 绑定到端口；函数实现上方的 `@efw.function`、`@efw.property` 注释声明源码属性，当前值只从函数体读取。
- **源码索引**：`project.open` 优先使用 `.efw/index/` 中的分片缓存；源码保存或外部变化后只标记受影响文件，后台增量刷新并通过 `index.start`、`index.updated`、`index.error` 事件通知 UI。缓存属于工具数据，不写入 `efw.json`。
- **STM32 工程导入**：`project.import` 接受工程目录、`.ioc` 或 `MDK-ARM/*.uvprojx`，在原目录新增 `efw.json`。`platform` 保存 CubeMX/Keil 元数据、源码根目录和头文件搜索路径；导入不复制或重写原工程文件。v2 生成结果是 `generated/efw_app.c`、`efw_slots.c`、`efw_generated.h`、`efw_slots.h`，不会覆盖 CubeMX 的 `main.c`；工程通过生成的 App Runtime 入口接入调度器。
- **执行控制**：`task.init.init` 和 `task.tick.tick` 都是 `event/void` 调度输出；`sensor.custom`、`processor.custom`、`actuator.custom` 统一使用 `run/done` 控制端口；同步函数的数据连线同时形成执行依赖，`sensor.value -> processor.in -> actuator.in` 会自动按顺序调用。`run/done` 保留给调度、异步、手动或显式控制场景。
- **通信边界**：`event.publisher`/`event.subscriber` 同时提供事件端口和数据载荷端口；subscriber 另有 `poll` 事件端口，由所属模块的 `task.tick` 显式驱动。它们放在模块子蓝图中，模块卡片会自动派生事件槽位与 `*_payload` 数据槽位。上层蓝图用 `event.topic` 路由模块事件；话题名与载荷类型必须一致，模块槽位不能直接互连。生成的 STM32 runtime 为每个 topic 建立单槽 latest-value mailbox 和序号，publisher 只发布快照，subscriber 在自己的调度周期消费，不把 OLED、UART 等慢设备串进 publisher 的调用栈；支持一个发布端到多个订阅端。`payload_type=record` 时，topic 通过 `payload_c_type`、`payload_c_header`、`payload_publish_fn`、`payload_subscribe_fn` 声明真实 C 消息；示例使用 `SensorSample`、`MotorCommand`、`RobotStatus`，各 topic 只复制自己的字段，不再传递整份 `RobotContext`。
- **实时性边界**：当前目标平台使用单线程 cooperative scheduler，不引入 RTOS 线程栈和上下文切换；`SysTick_Handler` 只维护 HAL tick，USART ISR 只收发环形缓冲和完成标志。遥测发送使用 `HAL_UART_Transmit_IT`，OLED 刷新拆成小块由后台 service 推进。MPU6050 的同步 I2C 读取仍是剩余的最坏延迟来源；如果要达到硬实时 deadline，下一步应把 MPU I2C 改成异步状态机，不能仅靠加 RTOS 解决。
- **状态机**：`state.state`、`state.branch` 在所属画布同层显示，通过 `machine` 属性组成状态组；`state.state.enter/run` 表示状态进入与执行，`state.branch.in/true/false` 表示分支路径。`state.run → state.enter` 产生自动转换，`state.run → branch.in → branch.true/false → state.enter` 产生带路径事件或自动回落的转换。编译器按 `parent + machine` 生成持久化状态枚举、pending 事件和 `switch` step；回环由状态转换回指实现，不展开成无状态分支；每次 step 最多执行一次，避免自动转换形成单 tick 无限循环。
- **`links[]`**：`{id, kind, channel, from: {node, port}, to: {node, port}, read?, priority?}`；端口契约（inputs/outputs、`channel`、`value_type`）由注册表声明，**描述符驱动**画布端口渲染与属性面板——新增组件类型不改界面代码。
- 连接合法性（v2 编译器 `resolve` 校验）：类型在注册表内、端口存在且方向正确（out→in）、`channel` 与 `value_type` 严格匹配、普通输入端口单来源、无重复连线；同一画布中的状态节点可以与普通组件连线，状态机内部允许多个前驱汇入同一 `state.state.enter`；组件 `bindings` 中的 C 函数跨层校验存在性与签名。
- 画布交互（照 Qt 工作台形式）：**无限画布**（无边界，允许负坐标）、拖节点（网格吸附）、端口拖线、滚轮/工具条缩放（+/−/重置，带百分比）、空白平移、Delete 删除；**世界坐标网格**随平移缩放移动；左侧面板带**搜索框与 ▾ 可折叠分类**（TemplatePalette 形式，点按插入）；新组件按 220×140 错位摆放防重叠。

### 6.10 C 类型元数据与组件属性边界

- `project.open` 返回 `types[]`，当前包含命名 `struct`/`union` 的字段名、C 类型、PortContract 可映射类型、文件、作用域和行号。
- `types[]` 是源码事实索引，不根据字段名自动生成 PID、传感器或执行器属性；组件语义仍由注册表与 `efw.json` 明确声明。
- 绑定函数的第一个命名记录类型指针可以作为组件上下文；解析器报告 `ctx->field` 的 `read`、`write` 或 `read_write` 访问，右侧属性栏只读展示访问事实。
- 不在无编译目标信息时计算字段字节布局。指针宽度、对齐、编译器扩展和 `#define` 条件分支必须由后续构建配置或 Clang 后端提供。
- `/home/aaa/lession` 的 tree-sitter + 自定义类型系统可作为浏览器预览参考，但其 x86-64 教学 ABI 和受限解释器不作为 EFW 工程的权威编译语义。

## 7. UI 结构

### 7.1 布局（CSS Grid，不引布局库；视觉完全照 VS Code）

```text
外壳 grid-template-rows: 35px 1fr 22px（标题栏 / 主体 / 状态栏）
主体 grid-template-columns: 48px 300px 1fr（活动栏 / 资源管理器 / 编辑区）
编辑区 = Tab 条(35px) + 面包屑(22px) + Monaco + 底部面板（问题/输出，可收起）
```

- **标题栏**：真菜单栏（VS Code 式：点击展开、悬停切换、Esc/点外关闭）+ 居中 command center（项目名）+ 右侧"切换项目"。菜单分两类：**可用**——文件（新建文件/打开项目/保存/全部保存/关闭编辑器）、编辑（撤销重做/剪切复制粘贴/查找替换/行注释）、选择（全选/行复制与移动，编辑类经 `editorBus.ts` 下发给活动 Monaco 编辑器）、查看（问题/输出/搜索/切换侧边栏/聚焦资源管理器）、转到（快速打开/转到行/上下问题）、运行（**生成 generated/**、**配置并构建（CMake，F7）**——日志经事件流实时进输出面板）、帮助（欢迎页/关于）；**置灰**——运行下的调试三项、终端（能力未到，不放假按钮）。
- **快捷键**：`Ctrl+S` 保存、`Ctrl+W` 关闭编辑器、`Ctrl+B` 侧边栏、`Ctrl+P` 快速打开文件、`Ctrl+G` 转到行（编辑器聚焦时交给 Monaco 自带）、`Ctrl+N` 新建文件、`Ctrl+Shift+M/U/E` 问题/输出/资源管理器、`F8`/`Shift+F8` 上/下一个问题。浏览器对 `Ctrl+N/W` 有保留键限制，Electron 内完整生效。
  - **活动栏**：48px 竖条，codicon 风格图标。**可用**：**蓝图（第一个图标）**——侧栏为文件树样式的蓝图导航，主蓝图根节点下展开 module 子图；state.state、state.branch 在所属画布同层显示，点击节点选中目标；资源管理器、搜索（`SearchView`：防抖全项目搜索、`.*` 正则与 `Aa` 大小写开关、结果按文件分组、点击经 `revealInFile` 跳到行列）；切换行为照 VS Code——点非活动图标换视图，点活动图标收起侧栏；底部齿轮菜单（欢迎页/关于）。**置灰**：源代码管理、运行和调试、扩展（对应后续路线，不放假按钮）。
- **资源管理器**：300px。项目分区（New File / Reload 图标按钮 + 内联新建输入框，校验 `^(src|board)\/[a-zA-Z0-9_/-]+\.(c|h)$`）；文件树目录可折叠（目录在前、字母序），根层 `efw.json`、`src`、`board` 与 `generated/` 子文件按层级对齐，创建的是**未保存草稿**（`rev=''`），Ctrl+S 才落盘。
- **编辑器 Tab**：文件图标 + 文件名 + 未保存圆点/悬停关闭；关闭未保存 Tab 先 `confirm`；`Ctrl/Cmd+S` 保存、`Ctrl/Cmd+W` 关闭；活动 Tab 顶部 1px 白线。**固定"蓝图"页签**（图表图标，永远在 Tab 栏最左）：efw.json 的 Qt 工作台式自定义编辑器——
  - **组件图**：左侧可搜索/折叠的语义组件面板，中央无限 SVG 画布，右侧属性面板；组件卡片支持拖动、缩放、平移、端口连线和 data/event 两种边；卡片会按端口文本自适应宽度并换行，槽位默认按连接目标纵坐标排序，也可在属性面板用 `input_order`/`output_order`（逗号分隔端口名）固定顺序；模块子蓝图内的 publisher/subscriber 会自动投影为上层模块槽位，跨模块事件必须经 topic 总线；状态机及其状态/分支节点不再切换子页面，直接在所属画布同层编辑。
  - **函数绑定**：先创建 `sensor.custom`、`processor.custom` 或 `actuator.custom` 等语义卡片，再从当前蓝图作用域选择函数：主蓝图只显示 `src/`、`board/` 根目录函数，模块只显示自身 `source_dir` 及子目录函数；签名解析结果刷新参数槽、返回类型提示、源码文件/行号与属性摘要。`task.init`/`task.tick` 只负责产生目标平台调度事件，不绑定 C 函数。
  - 蓝图由 `BlueprintSession` 拥有模型/布局草稿及写队列，保存经 `blueprint.save/apply`，不自动完整检查；端口展示经编辑期 resolve，完整 `blueprint.check` 由用户显式触发。`efw.json`、`layout.json` 和生成物作为只读文档查看，源码草稿由 `TextDocuments` 单独拥有，避免双写模型。
  - 愿景对齐（可视化架构对话）：Design View 与 Runtime View 是同一张图——当前这套盒子/节点/走线就是 Runtime 高亮（状态点亮、连线频率、断流告警）的宿主；先落地条件已留好（蓝图 v2 模型、事件流通道）。
- **面包屑**：`项目名 › src › app.c`。
- **编辑区**：只有 Monaco，观感照 VS Code（14px、minimap、行高亮、不自动换行）。`.c/.h` 用 `c` 模式（复用 cpp 的 conf/monarch，需 `monaco-language.d.ts` 声明），`efw.json` 用 `json` 模式；深浅色跟随系统。
- **底部面板**：两个 Tab（问题/输出，11px 大写、活动项底部白线）。
  - 问题：`blueprint.check` 的 v2 diagnostics（level 图标 + message + at）；空态"没有问题。模型分析通过。"；带 `file` 的诊断**可点击**：打开对应文件并跳到该行（Monaco `revealLineInCenter`），同时以 Monaco marker（波浪线）标在编辑器里。
  - 输出：时间戳 + 服务操作消息（打开/保存/冲突/错误）；保存失败自动切到此面板。
  - 面板自动弹出只在出现 error 级诊断时发生，warn/info 不打扰。
- **状态栏**：VS Code 蓝（`--statusbar-bg`）。左：错误/警告计数（图标）；右：当前文件（未保存加 ●）、行/列、空格: 4、UTF-8、LF、语言、模型 hash。
- 颜色只许用 `styles/tokens.css` 的变量（Dark+/Light+ 两套，照抄 VS Code 默认主题）；文件类型图标颜色（C/H/JSON）也是 token；测试定位用 `data-id` 属性，不依赖中文文案。
- **编辑器页懒加载**：`App.tsx` 用 `React.lazy` 挂 Editor（含 Monaco，约 2.5MB），欢迎页秒开；monaco 相关 chunk 只在打开项目后拉取。

### 7.2 文件与职责

```text
ui/
  main.tsx                  createRoot + StoreProvider
  App.tsx                   无项目 → Welcome；有项目 → Editor
  store.tsx                 项目生命周期（见 §6.5）
  rpc.ts                    call/onEvent/pickDirectory；自动识别 Electron 桥
  types.ts                  Diagnostic / Analysis / Opened（与后端字段一一对应）
  template.ts               模板标记解析（与后端同一套规则）
  monaco.ts                 Monaco 本地打包：worker、c/json 语言注册
  components/SourceEditor.tsx  Monaco 封装：模板锁定、只读拦截、深浅色
  components/V2PlanPanel.tsx   v2 检查/预览/提交 + 画布容器
  components/V2Canvas.tsx      v2 画布：节点/连线/检查器交互
  components/v2BlueprintController.ts  新增/删除/布局清理等纯函数
  hooks/useV2Blueprint.ts      串行保存、双 revision、50 步撤销/重做
  pages/Welcome.tsx         打开 / 新建 / 最近项目
  pages/Editor.tsx          工作台：Tab、资源管理器、Problems、输出、状态栏
  styles/tokens.css         唯一颜色来源
  styles/app.css            布局与组件样式
tools/bridge.mjs            Vite 中间件：POST /rpc → stdio，GET /events → SSE
desktop/main.mjs            Electron 主进程：spawn 服务、stdio↔IPC、白名单
desktop/preload.cjs         contextBridge 唯一桥：{call, pickDirectory, onEvent}
tests/test_core.py          服务层 unittest（直接调 dispatch，不起进程）
tests/bridge.test.mjs       node --test：对真实 stdio 服务做 HTTP/SSE 往返
```

## 8. 运行与开发

### 8.1 两种运行形态（同一份 UI 代码）

| 形态 | 命令 | 传输 | 用途 |
| --- | --- | --- | --- |
| 浏览器开发 | `npm run dev` | 开发桥（Vite 中间件拉起 `uv run python -m efw_studio.server`） | 日常开发、手测 |
| 桌面 | `npm start` | Electron 主进程 spawn 服务 | 最终形态、目录对话框 |

`rpc.ts` 检测 `window.efw`（preload 注入）自动切 IPC，界面代码零改动。

示例项目：`examples/blink_demo/`（含模板标记的 app.c/gpio.c、嵌套的 src/util/），浏览器地址栏路径直接填 `/mnt/d/efw_studio/examples/blink_demo`，Windows 侧填 `D:\efw_studio\examples\blink_demo`。

### 8.2 环境约定（实测过的坑，直接照做）

- 环境示例：WSL；Node/npm、uv 与 CMake/编译器需在对应运行环境可用。Python 用 `uv run` 管理，`requires-python = ">=3.10"`；依赖包括 jsonschema、pycparser、rfc8785 等，以 `pyproject.toml` 和锁文件为准，不是纯标准库应用。
- `/mnt/d` 是 Windows 挂载盘，I/O 慢，命令给足超时。
- **Vite watch**：挂载盘收不到 inotify 事件，热更新会静默失效 → `usePolling: true` + `interval: 1200`，同时 `ignored` 掉 `node_modules / dist / .venv / __pycache__ / .git`，否则每轮 stat 上万文件。
- **Vite 预优化**：`optimizeDeps.include` 预列 `@monaco-editor/react`、`monaco-editor/esm/vs/editor/editor.api`、`monaco-editor/esm/vs/basic-languages/cpp/cpp.js`，避免首次打开源码整页重载。
- **`base: './'`**：Electron 打包后 `loadFile` 加载 `dist/`，相对路径必需。
- **Monaco 本地打包**：worker 用 `?worker` 导入并设 `self.MonacoEnvironment`，不访问 CDN。
- **Electron 安装**：WSL 无显示器，装依赖 `ELECTRON_SKIP_BINARY_DOWNLOAD=1 npm install --no-audit --no-fund`；GUI 验证在 Windows 侧（`D:\efw_studio`）完整安装后 `npm start`。
- **Windows 兼容预留**：`server.py` 开头 `sys.stdin/stdout.reconfigure(encoding='utf-8')`，防 GBK 环境协议乱码。
- **前端超时**：120 秒；超时必须抛 `TIMEOUT` 错误，不许让界面停在“保存中”。

### 8.3 验证命令（每阶段都跑）

```bash
cd /mnt/d/efw_studio
uv run python -m unittest discover -s tests -p 'test_*.py'   # 服务层
node --test tests/bridge.test.mjs                            # 真实 stdio 往返
node --test tests/ui.test.mjs                                # 无头浏览器 e2e（Playwright，data-id 定位）
npm run typecheck                                            # tsc --noEmit
npm run build                                                # tsc + vite build
```

## 9. 扩展点（为后续阶段预留，第一阶段不实现）

1. **事件通道已通**：`/events` SSE 与 Electron `webContents.send('efw:event')` 已就绪，后续生成/调试的事件流直接往里写。
2. **方法表可扩展**：先修改 `protocol.py`、接入公共业务与 Service 分发，再生成 `protocol.json`，由传输层消费同一份白名单；不能在 Electron 单独手加另一份能力定义。
3. ~~**诊断可跳转**~~（已实现）：C 签名诊断带 `file`/`line`，问题面板点击跳转 + Monaco marker 已打通（§6.6、§7）。
4. **活动栏可扩展**：蓝图/调试/生成页复用 Shell、RPC、Problems/Output，不动布局。
5. **草稿持久化**：`rev==''` 的未保存草稿协议语义已成立，后续加 localStorage 持久化与冲突恢复。

## 10. 第一阶段验收

- 服务层：`unittest` 全绿——create/open、读写、CONFLICT、TEMPLATE、analyze 诊断、路径安全、未知方法、坏请求不崩服务。
- UI：浏览器走完 新建项目 → 打开 → 编辑 `efw.json` 与 `.c` → 保存 → 冲突保护 → Problems 显示诊断。
- Electron：`npm start` 打开同一界面，`window.efw` 自动生效，界面零改动。
