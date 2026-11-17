# EFW Studio 重构方案：仿 VS Code 的最小编辑器

> 交接文档：给下一个会话的 agent / 开发者。
> 工作区：`/mnt/d/efw_studio`（Windows 路径 `D:\efw_studio`）。
> 当前状态：除本文档和 `.git`（尚无 commit）外为空，一切从零开始，按本文档实施。
> 参考实现：`/mnt/d/framework/tools/studio/`（Qt 工作台实现；只复用交互与模型思路，不整体迁移）。

---

## 1. 一句话定位

为嵌入式 C 应用做一个**本地优先的最小代码编辑器**：打开 EFW 项目、编辑 `efw.json` 与 `src/`、`board/` 源码、保存并看到诊断。界面与交互参照 VS Code 的布局与设计思路，但只实现其中编辑器相关的一条最小链路。

## 2. 当前决定

### 2.1 技术路线（已定，不再摇摆）

```text
React + Vite        界面层：欢迎页 + 编辑器工作台
Monaco Editor       代码编辑器组件（嵌入 React，不是独立前端）
Electron            桌面宿主：窗口、目录对话框、启动 Python 服务、IPC
Python Service      本地后端：项目、文件、revision、诊断（唯一权威）
stdio JSON Lines    UI 与服务之间的唯一协议
```

明确不做 Code-OSS / VS Code Extension。理由：当前只需要编辑器，不需要 Extension Host、扩展生态、SCM/Tasks 等完整 IDE 能力；自建壳可控、可打包、无许可证负担。将来若确需 VS Code 生态，Python Service 与协议可原样接入 Extension，此路线不作废。

### 2.2 第一阶段范围

只做一条最小可运行链路：

```text
打开项目 → 资源管理器列出文件 → Monaco 编辑 → Ctrl+S 保存（带 revision 冲突保护）
→ project.analyze → Problems 面板显示诊断 → Output 面板显示服务消息
```

### 2.3 明确暂不做

- 蓝图画布、数据流、状态机、通信建模等业务页面。
- 生成 / 构建 / 调试 UI。
- 命令面板、多编辑器分组、Diff 视图、诊断点击跳转。
- 新建文件向导、草稿持久化、自动保存。
- 打包分发（electron-builder、PyInstaller）。

以上不是取消，是排期：等最小编辑器稳定后再逐个加入，且必须复用同一个 Shell、RPC 与 Problems/Output 机制。

## 3. 目录结构（要创建的）

```text
efw_studio/
  STUDIO_REFACTOR_PLAN.md    本文档
  docs/ARCHITECTURE.md       架构文档：组件划分、协议、安全不变量（实现与本文档冲突时以它为准）
  package.json               React/Vite/Monaco/Electron 依赖与脚本
  tsconfig.json              strict + Bundler resolution，include: ui
  vite.config.ts             dev server、开发桥、轮询 watch（见 §8）
  index.html                 唯一入口
  pyproject.toml             Python 服务（pycparser 为 C 声明索引依赖）
  efw_studio/                Python 包
    fsutil.py                ServiceError / safe_path / atomic_write / digest / canonical_hash
    project.py               项目 CRUD、文件读写、revision、模板检查、analyze
    service.py               方法调度表（白名单）
    server.py                stdio JSON Lines 服务入口
  ui/
    main.tsx                 createRoot + StoreProvider
    App.tsx                  没有项目 → Welcome；有项目 → Editor
    store.tsx                项目生命周期状态（open/create/close/reload/recent）
    rpc.ts                   call/onEvent/pickDirectory（浏览器桥与 Electron IPC 二选一）
    types.ts                 Diagnostic / Analysis / Opened
    template.ts              EFW USER 模板标记解析（与后端同一套规则）
    monaco.ts                Monaco 本地打包、worker、c/json 语言注册
    components/SourceEditor.tsx   Monaco 封装：模板锁定、只读拦截
    pages/Welcome.tsx        打开 / 新建 / 最近项目
    pages/Editor.tsx         编辑器工作台（§4 的全部界面）
    styles/tokens.css        唯一颜色来源
    styles/app.css           布局与组件样式
  tools/bridge.mjs           Vite 中间件：POST /rpc → stdio，GET /events → SSE
  desktop/main.mjs           Electron 主进程
  desktop/preload.cjs        contextIsolation 下唯一桥
  tests/
    test_core.py             服务层 unittest（直接调 dispatch）
    bridge.test.mjs          node --test：对真实 stdio 服务做往返
```

## 4. 界面布局（仿 VS Code）

```text
┌─────────────────────────────────────────────┐
│ EFW / 项目名 / 路径                  切换项目 │  标题栏 34px
├──────┬──────────────┬───────────────────────┤
│ 活动 │ 资源管理器    │ [efw.json] [src/app.c] │  编辑器 Tab 34px
│ 栏   │ 项目名        ├───────────────────────┤
│      │  efw.json     │                       │
│ 代码 │  src/         │     Monaco 编辑器      │
│      │  board/       │                       │
│      │ [新建文件…]    │                       │
│      │               ├───────────────────────┤
│      │               │ 问题 0 │ 输出 │  保存  │  底部面板（可收起）
├──────┴──────────────┴───────────────────────┤
│ 项目名 · 0 错误 0 警告        文件名 · 模型hash│  状态栏 22px
└─────────────────────────────────────────────┘
```

各区域职责与实现要点：

- **标题栏**：EFW 标识、项目名、路径（溢出省略）、"切换项目"按钮（回欢迎页）。
- **活动栏**：48px 竖条，第一阶段只有一个"代码"项。保留结构是为了以后加"蓝图 / 调试 / 生成"时不动布局。
- **资源管理器**：244px。`efw.json` 置顶，其余文件按顶层目录（`src/`、`board/`）分组；底部一个"新建文件"输入框（校验 `^(src|board)\/[a-zA-Z0-9_/-]+\.(c|h)$`），创建的是**未保存草稿**（revision 为空），保存时才落盘。
- **编辑器 Tab**：文件名 + 未保存圆点 + 关闭按钮；关闭未保存 Tab 要 `confirm`；`Ctrl/Cmd+S` 保存、`Ctrl/Cmd+W` 关闭。
- **编辑区**：只有 Monaco。C/H 用 `c` 语言模式（复用 cpp 语法定义），`efw.json` 用 `json` 模式。深浅色跟随系统。
- **底部面板**：两个 Tab。
  - **问题**：`project.analyze` 返回的 diagnostics（level 图标 + message + at）；空态写"没有问题。模型分析通过。"
  - **输出**：时间戳 + 服务操作消息（打开/保存/冲突/错误）；保存失败时自动切到输出面板。
- **状态栏**：项目名、错误/警告计数（有错误时高亮）、当前文件、模型 hash。

布局用 CSS Grid（`grid-template-rows: 34px 1fr 22px` 外壳 + `48px 244px 1fr` 主体），不引第三方布局库。颜色只许用 `tokens.css` 的变量。

## 5. 服务协议

### 5.1 传输

- 服务进程：`uv run python -m efw_studio.server`，stdio JSON Lines。
- 请求：`{"id": <seq>, "method": "...", "params": {...}}`；响应：`{"id", "result"}` 或 `{"id", "error": {"code", "message"}}`。
- **stdout 只许输出协议行**，日志一律 stderr（打印一行 `efw studio service ready` 即可）。
- 桥接层（Vite 中间件 / Electron 主进程）对无法 JSON 解析的行：写 stderr 并**丢弃但不得吞掉后续响应**；响应按 `id` 配对，未匹配 `id` 的事件行转发 SSE / 窗口。
- 前端超时 120 秒（虚拟构建类操作慢），超时必须报错，不许让界面停在"保存中"。

### 5.2 方法表（第一阶段全部 5 个方法）

| 方法 | 参数 | 结果 / 行为 |
| --- | --- | --- |
| `project.create` | `path`（绝对路径）, `name` | 空目录里建 `efw.json`（`{"version":1,"name":...}`）、`src/`、`board/`，返回 `project.open` 同构结果 |
| `project.open` | `path` | `{path, name, model, revision, files}`；`files` 是 `src/`、`board/` 下递归的 `.c/.h` 相对路径（排序，排除点开头） |
| `project.analyze` | `path`, `model` | `{ok, hash, diagnostics[]}`；第一阶段只校验 `efw.json` 结构（§6.1），hash 是 canonical JSON 的 sha256 前 12 位 |
| `file.read` | `path`, `name` | `{name, content, revision}` |
| `file.write` | `path`, `name`, `content`, `rev` | 新文件 `rev` 传空；已存在文件 `rev` 必须等于磁盘内容摘要，否则 `CONFLICT`。返回同 `file.read` |

### 5.3 错误码（ServiceError 的 code，前端据此分支）

`BAD_PATH`（路径不合法/越界）、`BAD_NAME`、`NOT_FOUND`、`NOT_EMPTY`、`BAD_MODEL`、`CONFLICT`（外部修改/已存在）、`TEMPLATE`（模板标记损坏）、`BAD_METHOD`、`BAD_PARAMS`、`INTERNAL`。

message 必须中文、可读、可行动（例：`src/app.c 已被外部修改。先复制需要保留的修改，再载入磁盘版本。`）。

## 6. 数据与安全规则

### 6.1 efw.json 校验（analyze 的全部规则）

- 顶层必须是对象。
- `version` 必须是 `1`。
- `name` 必须匹配 `^[a-z][a-z0-9_]{0,23}$`（它进入生成的 C 标识符，创建后不可改）。
- 诊断结构：`{level: 'error'|'warn'|'info', at: 'efw.json/version', message, hint}`；`at` 用 `<文件>/<字段>` 路径，将来跳转直接可用。
- 其余字段第一阶段不校验（模型编辑是后续阶段）。

### 6.2 文件 revision

- `revision = sha256(content)[:12]`。
- 保存三态：新文件（`rev=''`，目标不存在）→ 创建；正常（`rev` 匹配）→ 原子覆盖；不匹配 → `CONFLICT`，**绝不静默覆盖用户文件**。
- 前端遇到 `CONFLICT`：保留编辑器草稿，输出面板提示，用户自己决定载入磁盘或手动合并。
- 写盘必须 `tempfile` + `os.replace` 原子替换。

### 6.3 源码模板标记

- 规则与参考实现 `ui/template.ts` 相同：函数体位于 `/* EFW USER BEGIN <name> */` 与 `/* EFW USER END <name> */` 之间，标记外是工具维护的固定结构。
- 后端 `file.write` 只做最小检查：BEGIN/END 必须成对，否则 `TEMPLATE` 错误。
- 前端 `SourceEditor` 做完整锁定：标记外只读（拦截输入/粘贴），未保存内容里固定结构变化时触发 undo 并提示。

### 6.4 路径安全

一切文件操作过 `safe_path`：拒绝空路径、反斜杠、绝对路径、空段、`.`/`..`，resolve 后必须仍在项目根内（防符号链接逃逸）。只允许编辑 `efw.json` 与 `src/`、`board/` 下的 `.c/.h`。

## 7. 实施阶段与验收

### 阶段一：Python Service + 测试

实现 `fsutil / project / service / server` 与 `tests/test_core.py`。

验收：`uv run python -m unittest discover -s tests -p 'test_*.py'` 全绿；覆盖 create/open、写读、CONFLICT、TEMPLATE、analyze 诊断、路径安全、未知方法。

### 阶段二：UI 壳 + Monaco + 开发桥

实现 §3 全部 UI 文件与 `tools/bridge.mjs`，`npm run dev` 起服务。

验收：浏览器里走完 §2.2 的完整链路：新建项目 → 打开 → 编辑 `efw.json` 与 `.c` → 保存 → 冲突保护 → Problems 显示诊断。

### 阶段三：Electron 壳

实现 `desktop/main.mjs`（spawn Python 服务、stdio↔IPC、`ipcMain.handle` 白名单：仅 §5.2 的 5 个方法 + `pickDirectory`）与 `preload.cjs`（`contextBridge.exposeInMainWorld('efw', {call, pickDirectory, onEvent})`，`contextIsolation: true`，不给 node 能力）。

验收：`npm start` 打开同一个界面，`rpc.ts` 检测 `window.efw` 自动切 IPC，界面代码零改动。

### 每阶段通用验证命令

```bash
cd /mnt/d/efw_studio
uv run python -m unittest discover -s tests -p 'test_*.py'   # 服务层
node --test tests/bridge.test.mjs                            # 真实 stdio 往返
npm run typecheck                                            # tsc --noEmit
npm run build                                                # tsc + vite build
```

## 8. 工程与环境约定（实测过的坑，直接照做）

- **环境**：本机 WSL，node v24.11.1、npm 11.6.2、uv 0.11.17 都在 PATH；`/mnt/d` 是 Windows 挂载盘，文件 I/O 慢，命令给足超时。
- **Vite watch**：挂载盘上 inotify 收不到事件，热更新会静默失效——必须 `usePolling: true`，同时 `ignored` 掉 `node_modules / dist / .venv / __pycache__ / .git`，否则每轮 stat 上万文件把速度拖垮。
- **Vite 预优化**：`optimizeDeps.include` 预先列入 `@monaco-editor/react`、`monaco-editor/esm/vs/editor/editor.api`、`monaco-editor/esm/vs/basic-languages/cpp/cpp.js`，避免首次打开源码时整页重载。
- **`base: './'`**：Electron 打包后用 `loadFile` 加载 `dist/`，相对路径必需。
- **Monaco 本地打包**：worker 用 `?worker` 导入并设置 `self.MonacoEnvironment`，不访问 CDN；`c` 语言注册复用 cpp 的 conf/monarch（需要 `monaco-language.d.ts` 声明）。
- **Electron 安装**：WSL 无显示器，装依赖用 `ELECTRON_SKIP_BINARY_DOWNLOAD=1 npm install --no-audit --no-fund` 跳过二进制；GUI 验证在有桌面的 Windows 机器上做（那里 `npm start` 需要完整安装 electron）。
- **Windows 兼容预留**：`server.py` 开头 `sys.stdin/stdout.reconfigure(encoding='utf-8')`，防 GBK 环境协议乱码。
- **React 状态边界**：`store.tsx` 只管项目生命周期（project/busy/error/open/create/close/reload/recent）；草稿、Tab、面板、诊断都留在 `Editor` 局部状态。React 不读磁盘、不推导业务语义，一切经 `call()`。
- **测试定位**：UI 自动化测试用 `data-id` 等稳定属性定位，不依赖中文文案（后续阶段加 Playwright 时）。

## 9. 参考实现索引（只抄模式，不搬目录）

参考工程在 `/mnt/d/framework/tools/studio/`，以下文件与本项目一一对应，实现前先读：

| 参考文件 | 用途 |
| --- | --- |
| `tools/bridge.mjs` | Vite 中间件：/rpc、/events(SSE)、id 配对、污染行处理 |
| `ui/rpc.ts` | call/onEvent/pickDirectory 的双传输封装与超时 |
| `ui/components/SourceEditor.tsx` | Monaco 封装：模板锁定、按键拦截、深浅色 |
| `ui/monaco.ts` + `ui/monaco-language.d.ts` | 本地打包、worker、c/json 语言注册 |
| `ui/template.ts` | 模板标记解析（与后端同规则，直接复制） |
| `ui/store.tsx` | guard 串行、recent 列表、lastProject 恢复的模式 |
| `desktop/main.mjs` / `desktop/preload.cjs` | 服务进程管理、IPC 白名单、contextIsolation |
| `ui/styles/tokens.css` | 设计 token（颜色变量、字体），可直接复制 |
| `vite.config.ts` | 轮询 watch、ignored 列表、optimizeDeps |

注意：参考工程的业务模型（flows/machines/comm 等 34 项测试、模板四配方）属于后续阶段，第一阶段**不要**搬。

## 10. 后续路线（最小编辑器稳定之后）

1. **诊断增强**：C 函数签名扫描（`app.h` 声明 vs `src/` 实现）、`at` 点击跳转文件行、Problems 与 Monaco marker 打通。（已完成：analyze 现在还扫描签名，诊断带 file/line，问题面板可点击跳转）
2. **生成与构建**：`generate.preview/commit`（预览 → token → 提交，`generated/` 归工具、`src/` 归用户）、CMake 构建按钮与输出面板。（最小链路已完成：两阶段生成 + cmake 构建事件流实时进输出面板 + generated/ 只读展示；生成页与构建选项 UI 属后续迭代）
3. **虚拟调试**：`debug.start/control/stop` + 事件流（`/events` SSE 与 Electron 事件通道已预留）。
4. **活动栏扩展**：蓝图（数据流/状态机）、生成页、调试页——每页复用 Shell、RPC、Problems/Output。（蓝图已落地：以 efw.json 自定义编辑器形式挂在 Tab 栏，模型 schema v1 + SVG 状态图 + 表单编辑，保存走 revision 链；拖拽布局与生成页/调试页属后续）
5. **编辑器质量**：草稿持久化（localStorage + 冲突恢复）、大文件保护、命令面板。
6. **打包分发**：PyInstaller 打后端、electron-builder 打壳。

## 11. 开工顺序（给下一个会话）

1. 读本文档 §5–§8。
2. 按 §3 建目录与配置文件（package.json / tsconfig / vite.config / pyproject / index.html / .gitignore）。
3. 阶段一：Python Service + test_core.py → 跑绿。
4. 阶段二：UI + bridge → typecheck/build 绿，浏览器手测完整链路。
5. 阶段三：Electron → Windows 桌面机验证 GUI。
6. 全部通过后做首个 git commit。
