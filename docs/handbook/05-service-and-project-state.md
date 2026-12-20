# 05 服务与工程状态

[返回文档库](../README.md) · [上一章：组件与编译链](04-components-and-compiler.md) · [下一章：交互工作流](06-cli-and-visual-workflows.md)

## 1. 服务系统不是另一套编译器

服务负责把“操作一个本地工程”变成有边界的业务动作；蓝图语义仍由公共 compiler 实现。CLI 可以直接使用公共工程/编译模块，也可以通过 `Service.dispatch` 调用同一业务能力，不要求为每次本地调用起 stdio 进程。

| 模块 | 责任 |
| --- | --- |
| `fsutil.py` | 路径约束、摘要、原子文件替换、服务错误 |
| `project.py` | 工程创建/导入/打开、文件访问、源码发现、索引缓存及搜索 |
| `project_session.py` | 将当前工程组装成不可变 `ProjectSnapshot` |
| `source/` | C 声明、记录类型、源码快照、include/define 和工具链上下文 |
| `studio/v2.py` | 草稿保存、稳定 ID 操作、编辑期解析、完整检查适配 |
| `studio/transaction.py` | 工程写事务、revision 比较、journal 与幂等 |
| `studio/v2_generate.py` | 生成预览/提交、token、产物 manifest |
| `studio/components.py` | 工程组件目录、描述符检查、保存/删除边界 |
| `build.py`、`platform/` | 构建体检、目标资源、命令计划与目标操作 |
| `service.py` | 白名单分发、构建会话、后台索引和事件 |
| `server.py` | stdio JSON Lines 外壳，响应配对和异常封装 |

`project.open` 的缓存索引与 `load_snapshot` 的编译事实读取不是同一个对象。前者服务快速浏览并可能后台刷新；后者为一次检查/生成准备完整输入，不应把 UI 看到的旧函数列表直接作为编译事实。

这里的“快照”是单次编译使用的只读 DTO，不是文件系统原子快照，也不是深冻结的所有输入。模型、源码、资源和 Runtime 摘要按顺序读取，没有冻结工程目录；读取过程中的外部修改不能视为已受事务隔离。

## 2. 两种图解析，两个目的

| 动作 | 用途 | 不应该做什么 |
| --- | --- | --- |
| `blueprint.resolve` | 为当前编辑草稿解析节点/端口等展示元数据 | 不应触发完整工程检查或要求未完成组件已可生成 |
| `blueprint.connection.check` | 判断一条候选连线的局部方向、端口与类型等约束 | 不能当作全图通过证明 |
| `blueprint.check` | 读取工程快照，执行完整编译检查并形成 plan | 不写生成产物；不会自动提交内存中尚未保存的草稿 |

因此“画布能显示节点”“线能连接”“项目可以生成”是三个不同判断。编辑期 issues 与手动 check diagnostics 应分开呈现。

check 不执行 codegen，部分 ABI/参数映射错误仍可能在生成预览阶段发现；有 plan 不是生成必定成功的保证，生成成功也不是 C 编译/链接或运行通过的证明。

## 3. 操作与副作用表

下表的“只读”指不修改应用语义文件/硬件；索引和工具缓存另有说明。

| 操作 | 主要输入 | 主要输出 | 副作用 |
| --- | --- | --- | --- |
| `project.create` | 空目录、名称 | 新工程状态 | 新建 `efw.json`、源码目录 |
| `project.import` | 外部工程目录/元数据 | 导入模型 | 新增 `efw.json`；不改写 vendor 工程 |
| `project.open` | 工程路径 | 模型、revision、文件/索引、能力 | 可维护 `.efw/index/` 缓存、安排索引刷新 |
| `file.read` / `project.search` | 工程和相对路径/查询 | 文本、revision / 匹配 | 读取工程 |
| `file.write` | 文本、旧 revision | 新 revision | 原子写源码等允许文件，安排索引刷新 |
| `blueprint.save` | 草稿、可选布局、双 revision、operation ID | 保存确认 | 写模型/布局与 `.efw/operations/`，**不完整检查** |
| `blueprint.apply` | 稳定 ID 操作、revision、operation ID | 变更后模型/布局 | 经相同工程事务写盘 |
| `blueprint.resolve` / connection check | 草稿模型/候选线 | 展示元数据/局部诊断 | 不保存草稿 |
| `blueprint.check` | 磁盘工程快照 | diagnostics、resolved、plan、hash | 不写生成产物 |
| `generate.v2.preview` | 当前快照 | token、文件内容、摘要 | 不提交 `generated/` 或 `efw.lock` |
| `generate.v2.commit` | token、operation ID | 提交文件清单 | 重新生成/核对输入，写产物、manifest 与生成记录 |
| `build.doctor` | 模型、平台、工具状态 | checks、diagnostics | 体检，不构建/烧录 |
| `build.run` | 已解析 Backend 和工程 | session，随后事件 | 启动构建进程，写 build 输出 |
| `target.inspect` / flash plan / debug plan | 平台、制品、本机状态 | 能力/命令计划/阻塞理由 | 不执行烧录；可探测本机工具/探针 |
| `target.flash` | 制品、授权和原因 | 硬件操作结果 | **覆盖目标固件，需单独授权** |

完整方法与参数的源为 `efw_studio/protocol.py`；不要用这里的概念表替代协议源。

## 4. 五种身份，不要混用

| 名称 | 回答的问题 | 变化示例 |
| --- | --- | --- |
| file/model/layout revision | 磁盘上的这份文件是否仍是我读到的字节？ | 格式或内容变化都会改变字节 revision |
| `request_hash` | 这次返回是否对应同一个原始模型值？ | 数组重排、显示名称修改也可以改变它 |
| `semantic_hash` | 蓝图执行语义是否相同？ | 规范化 ID 集合顺序，剔除 label 等非执行信息 |
| `input_fingerprint` | 这次编译使用的全部相关输入是否仍相同？ | 模型语义、源码、注册表、平台资源、Runtime、构建上下文变化 |
| `operation_id` | 是否在重试同一次写操作？ | 同 ID 必须对应同一请求载荷，不是内容版本号 |

`revision_of` 使用 SHA-256 前 12 位；编译摘要使用 RFC 8785 JCS 规范化。旧的 `canonical_hash` 工具不应被当作编译器的 JCS 指纹算法。

`layout.json` 不参与生成语义。显示名称 `label` 用于阅读，生成标识仍由稳定 `id` 决定。不要因为拖动画布或改显示名称就宣布已生成 C 失效。

## 5. 保存草稿：允许不完整，但不允许无保护覆盖

### 普通文件

- 不存在的文件：`rev=''` 才能创建。
- 已存在的文件：调用方 revision 与磁盘匹配才写。
- 不匹配：返回 `CONFLICT`，保留草稿，由用户处理；不能静默强制覆盖。

### 模型和布局

`blueprint.save` 接受 `revisions.model`，写布局时还要求 `revisions.layout`。服务保留未知字段，做持久化边界校验；它**不要求绑定、连线和完整工程语义此刻成立**。

工程事务用 `.efw/write.lock` 排他，用 `.efw/operations/` 记录 payload、状态和恢复材料。失败时尝试回滚；遇到未知外部修改或恢复不确定时阻塞，而不是自作主张覆盖。

这是“带日志的可恢复多文件写入”，不是操作系统一次原子替换多个文件，也不是数据库隔离级别承诺。出现 `TRANSACTION_PENDING` 时先保留草稿并查看记录/锁；不要直接删除锁或 journal 来绕过问题。

## 6. 生成提交：预览不是授权永不过期

1. 预览执行公共编译器；失败时没有可提交文件和 token。
2. 成功返回文件内容与 `input_fingerprint` token。
3. 提交先检查幂等记录，再取得生成锁 `.efw/generate.lock`。
4. 重新预览当前输入；token 不同即拒绝，要求重新预览。
5. 写生成文件、`.efw/generations/` 记录和 `efw.lock`。
6. 只清理上一份 manifest 声明、且内容仍等于旧摘要的过时文件，避免误删用户修改。

生成器有写入异常恢复逻辑，但不同于模型保存的 journal 协议；不要将其描述为在任意断电时刻都保证整批文件自动恢复。`efw.lock` 表示生成输入及生成文件摘要，不是软件包依赖锁，也不是板卡 release manifest。

## 7. stdio、浏览器和 Electron

启动服务：

```bash
uv run python -m efw_studio.server
```

向 stdin 输入一整行 JSON：

```json
{"id":1,"method":"service.capabilities","params":{}}
```

stdout 返回同 ID 的 `result` 或 `error`；异步事件无请求 ID，带 `event`。日志写 stderr。调用方必须持续消费响应和事件，不能假定发送一次请求后只收到一行普通结果。

- 浏览器：UI `rpc.ts` 调开发桥 HTTP `/rpc`，事件经 SSE `/events`；桥转发至 stdio 服务。
- Electron：preload 暴露受限接口，主进程走 IPC，再转发至 stdio 服务。
- 两条传输都依赖同一协议方法表；新增协议从 Python 源生成 `protocol.json`，不要手工维护第二份白名单。
- stdio 主循环串行处理请求；索引/构建存在后台线程或子进程，事件可在请求之间到达。“单行循环”不代表整个系统无并发。

构建开始返回 session，不等于完成。UI/自动化应按工程路径和 session 匹配 `build.*` 事件；索引刷新用 `index.start`、`index.updated`、`index.error`。切换工程后旧事件不得污染新会话。

## 8. 信任边界

`safe_path` 拒绝绝对的工程内文件名、反斜杠、空路径段、`.`/`..`、符号链接及逃逸；工程根路径与工程内相对路径是两个不同参数。源码读写另有允许目录/后缀规则，导入工程按配置源码根扩展，不应硬编码成只有 `src/board`。

这些措施保护工程文件操作，但**不是不可信工程沙箱**。用户 C、Makefile/CMake、构建工具和工程组件实现最终会在本机编译或执行；只构建可信来源的工程，不要把本地开发服务公开暴露为远程编译服务。

## 代码与测试入口

- `efw_studio/protocol.py:37`：方法规格；`service.py:44`：分发及参数校验。
- `efw_studio/server.py:16`、`:27`：行输出锁与主循环。
- `efw_studio/project_session.py:77`：工程快照；`:27`：Runtime 源码摘要。
- `efw_studio/studio/v2.py:54`、`:240`：编辑期解析与无完整检查的保存。
- `efw_studio/studio/transaction.py:43`：可恢复工程写入。
- `efw_studio/studio/v2_generate.py:24`、`:42`：生成预览与提交。
- `efw_studio/compiler/canonical.py:68`、`:88`、`:138`：三类编译身份。
- 回归：`tests/studio/test_blueprint_save.py`、`test_blueprint_apply.py`、`test_v2_service.py`、`tests/bridge.test.mjs`。
