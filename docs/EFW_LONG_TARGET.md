# EFW 长期目标：统一实时框架与 G431 实机验收

本文是 EFW 后续工作的总目标和执行清单。它把框架完善、控制面命令和
STM32G431 实机验证视为一个连续项目，而不是互相独立的小任务。

## 1. 总目标

将 `efw/` 完善为一个可以在 Host、裸机/STM32 和后续 RTOS/Linux 后端上
复用的确定性运行时，并完成 CT117E-M4（STM32G431RBT6）上的安全实机验收。

最终应满足：

1. Module、Scheduler、App Runtime、生成 runtime 使用同一个执行模型。
2. Event、SPSC Channel、Mailbox、Pool 的生产者、消费者、所有权、内存序和
   外部 buffer 生命周期都有明确且可测试的契约；tracked Pool 必须拒绝
   double-free，legacy untracked Pool 明确标注调用方责任。
3. Scheduler 的时间、release、missed release、deadline、budget、jitter 和
   WCET 语义在 Host 与目标平台一致。
4. 平台后端提供时钟、临界区、IRQ 上下文、sleep、watchdog、safe-state、DMA
   完成等能力；Module 不创建线程。
5. Debug/LiteTune/文本命令属于低优先级控制面，不进入硬实时路径；UART
   `cmd` 可以安全查看 HAL、ADC、Timer、Scheduler 和性能信息。
6. 故障不止被观察，还能按策略记录、进入安全态、触发 watchdog 或复位。
7. Host 回归、静态分析、Sanitizer、feature-flag、ARM 编译、G431 DWT/栈/内存
   测量和 UART/SWD 实机结果均可复现并记录。

## 2. 不可改变的约束

- 实时路径和 ISR 不使用 `malloc`；存储由调用方或编译期静态区提供。
- Module 不创建操作系统线程；后端最多提供一个统一 runtime pump/调度上下文。
- 不实现通用 MPMC。Event 继续是多生产者/单消费者，Channel 是 SPSC。
- 不修改 `generated/` 作为隐藏修复手段；生成 runtime 必须通过正式适配边界接入。
- 控制命令、字符串查找、格式化、阻塞 I/O 不进入硬实时任务/ISR。
- 所有借用指针、owner token、request context、外部 buffer 必须有生命周期契约。
- G431 首轮只验证 UART、ADC、Timer、DWT 和安全显示；不初始化电机、继电器，
  I2C/SPI 需板级复用确认后才启用。

## 3. 当前基线

已经存在：

- 生命周期、诊断、numeric handle、静态注册表、Event、Mailbox、SPSC Channel、
  Pool、Scheduler 基础能力；
- UART/I2C/SPI/ADC/Timer STM32 async adapter；
- Host、Debug、Release、ASan/UBSan 回归，以及 CT117E-M4 临时 UART/ADC/Timer/LCD
  探针验证；
- `efw_cmd` 静态文本命令解释器：`help`、`status`、`echo`、静态应用命令表、
  分段输入、CR/LF、回显、退格和超长行保护。
- 仓库内 `examples/stm32_g431_cmd_demo/`：USART1 RX ring、`efw_cmd_feed()`、
  `hal.list`/`adc.read`/`timer.arm`/`timer.status`/`perf` 命令、ADC DMA、TIM6
  one-shot、DWT/临界区计数、bounded WCET/P95/P99/queue/stack 采样接口、ARM
  GCC Makefile 和链接脚本；普通安全镜像的下载和 SWD 全量比对属于历史
  G431 会话，不代表本轮新构建镜像已上板。
- Module Scheduler bridge、generated-runtime pump 和 Module 生命周期/配置写操作
  已增加统一的非阻塞执行 owner 保护：Scheduler-owned poll/tick 不会被公共手动
  pump API 再执行一次；Module poll 期间的 stop/bridge mutation 返回
  `EFW_ERR_NOT_READY`，生命周期回调内的同步控制重入返回 `EFW_ERR_BUSY`；tracked
  Pool 已增加静态 allocation bitmap double-free 检测，Module poll 回调不再执行
  隐藏的第二次 poll。

本轮继续推进（2026-10-21）：

- generated runtime 拒绝同一 runtime 的第二个 Scheduler pump，并覆盖外部注销
  与 `efw_init()` epoch reset 后的 stale binding 清理；
- Module stop 失败会恢复失败前的 Scheduler active 状态；
- Event 队列在未安装 platform backend 时拒绝 post/process/count/stats，确保
  MPSC/单消费者边界确实由 backend critical section 提供；
- SPSC 使用独立物理游标解决任意合法容量的 uint32 计数回绕，补充 capacity-3
  回绕回归；Mailbox 多 reader/sequence wrap、Pool bitmap 跨字节和 Scheduler
  absolute-anchor/missed-release 回归已加入；Scheduler 另有 10,000 次
  long-soak、启动迟到 jitter、deadline/budget 和 cycle-counter 回绕回归；
- 平台接口增加可选的 free-running cycle counter/frequency。Scheduler 优先用
  cycle delta 统计任务 runtime，未配置时回退到 time_us；G431 编译目标已绑定
  DWT CYCCNT，`perf` 输出 Scheduler 最大 cycle/jitter/迟到/漏发统计；
- Event 8-slot long-soak 已跨越 head/tail 回绕并验证顺序、drop/high-watermark
  统计；新增容器契约回归覆盖 Mailbox/Channel/Pool 的失败重初始化、外部 buffer
  复制边界、owner/指针错误、统计饱和、clear 保留统计和新 epoch 复用，且在
  `docs/EFW_FOUNDATION.md` 固化 async/request、command output 的借用生命周期表；
- 默认、Debug、Release、ASan/UBSan Host CTest、aggregate `-Werror`、feature
  builds 和 G431 ARM 构建均重新验证通过；Clang scan-build/Cppcheck 保持已知
  基线。新增 Registry 契约测试后，GCC 非 Debug 树为 `29/29`，GCC Debug 树为
  `30/30`。Clang 重新构建受容器缺少 `libclang-cpp.so.14` 阻塞，Clang TSan
  另受运行时限制，均单独记录为未完成。
- G431 target perf 增加静态 logarithmic histogram、P95/P99 bucket upper bound、
  UART ring queue latency、BSP-supplied IRQ-latency input 和 main-stack
  high-water sample；本轮只完成编译/链接，不能替代 DWT 实机记录。
- 历史 G431 `make release-check` 已验证 Flash/RAM 门禁、undefined-symbol 和
  ELF/BIN/HEX SHA-256；本轮 fresh ordinary 构建仍与保留的
  `release.sha256` 身份不一致，因此没有改写 manifest，也没有把新镜像当作
  可刷写 release。普通镜像另有 diagnostic/test-only symbol absence gate。
  F103 已增加 Keil AC6 `Program Size`/SHA-256 解析门禁，两者都只证明
  构建/镜像一致性，不证明实机安全。
- G431 诊断镜像增加了仅 `LCD_DIAG=1` 编译的有界 `stress.cpu <1..5000 us>`
  任务；它使用 `500 us` budget 和 `1 ms` deadline，`perf` 暴露 overrun、
  deadline miss 和最大运行时间。该任务不进入普通安全镜像。
- G431 target adapter 增加 IWDG、RCC reset reason 和固定四条 `.noinit` fault
  history；Scheduler fault observer 只写 bounded record，主循环只在完整 tick
  返回 `EFW_OK` 后喂狗。SWD 清除 feed gate 后已观察到 IWDG reset flag
  `0x24000000`（含 `RCC_CSR_IWDGRSTF`），
  且复位后 history 保留 reset/Scheduler fault 记录。
- G431 已增加独立 `WATCHDOG_TEST=1` 构建：仅该镜像注册
  `test.watchdog.nonreturn`，通过 SWD magic 触发非返回任务，由独立 IWDG
  有界终止；普通和 `LCD_DIAG=1` 镜像均不包含该任务。本轮已完成尺寸及
  undefined-symbol 构建证据，尚未进行该镜像的板上触发回归。

本轮最终补充（2026-10-21）：

- 新增并验证了 Scheduler enumeration 的回调重入/表变更拒绝、Module/State
  Machine enumeration 的 mutation rejection、ISR task-context rejection 和
  stale-epoch handle invalidation；这些回归进入 GCC 非 Debug `29/29`、Debug `30/30`
  测试矩阵。
- Clang `scan-build --status-bugs` 报告 `No bugs found`；GCC `-fanalyzer` 通过。
  Cppcheck 检查 `69` 个文件并返回成功，输出仅为 style/portability review
  建议，不作为运行时或硬件证据。
- G431 fresh build-only gates 通过：ordinary Flash `34,544 B` / RAM
  `8,100 B`，`LCD_DIAG=1` Flash `31,832 B` / RAM `8,004 B`，
  `WATCHDOG_TEST=1` Flash `34,660 B` / RAM `8,104 B`。undefined-symbol、
  ordinary-symbol 和 watchdog-symbol 分离检查均通过。
- fresh ordinary ELF/BIN/HEX SHA-256 分别为
  `dd0725c9dfc6f0e65da422bef27aed2cafd7851a7f67b14d8f711510859e5e91`、
  `15544127badc9fbda881e448ff8110d251c2da892359d6c6dc3b4f898f5caa2d`、
  `80548e975960c74ab9a800821d3fb7de72a546002da20af66fa991840f2d8073`；
  `release.sha256` 保持未修改，差异需先完成 source/manifest 审查。
- `pyocd list` 报告 `No available debug probes are connected`。因此本轮没有
  新的 G431 flash、SWD readback、watchdog trigger 或 UART capture；历史临时
  probe/COM5 记录继续单独标注，不能替代当前镜像的 HIL 证据。

- 新增 `efw_registry_contract_test`，统一覆盖 HAL/COMM/Sensor/Actuator/
  Algorithm/Module 的外部 pool、失败初始化保持现状、同 epoch populated reset
  拒绝、依赖注册回滚、枚举期间 mutation rejection，以及跨 epoch stale handle；
  同时覆盖 State Machine failed-init 的上下文和 guard rollback。

尚未完成：

- Module/Scheduler/App Runtime 的目标侧统一执行证据；Host 侧已补 Module poll/
  lifecycle/configuration 的统一 owner guard、App init/generated init/tick 的
  非递归 owner guard、canonical descriptor bridge 及 generated manifest wrapper
  lifetime 回归，并拒绝 populated Module registry 的同 epoch 清空，仍需目标
  长期运行与最终 HIL 证据；
- Mailbox/Event/Pool 的目标侧长期并发、ISR 真实时序和边界测量；Host 所能证明的
  所有权、复制、错误后复用、饱和和生命周期矩阵已补齐；
- 其它后端的完整 watchdog/safe-state 动作和后端矩阵；G431 IWDG/reset-history
  路径已有最小实机证据，独立非返回任务镜像已完成构建，仍需板上触发及更长
  时间 soak。
- G431 LiteTune 已接入独立 `LITETUNE_DIAG=1` 二进制目标，没有进入普通 ASCII
  镜像。目标 UART ISR 只转发字节，静态异步 TX buffer 在传输完成回调后才释放，
  应用 safe cycle 先执行 `sync_all` 再做有界 telemetry；当前只注册有界可写参数
  `litetune.report_period_ms`，普通监控点仍为只读。`make litetune-test` 的
  build-only 门禁为 Flash `55,772 B` / RAM `26,996 B`（诊断预算 64 KiB/30 KiB），
  不产生 release manifest 或硬件证据。
- G431 的干净 UART capture，以及 ADC/Timer 硬件 busy/cancel/error 覆盖；基础
  镜像下载、SWD readback、慢速命令消费和 ADC/TIM6 完成路径已有历史证据，
  当前 fresh image 仍未上板；
- G431 控制面仍缺少一份不受 DAPLink 桥接缓存影响的完整 UART 原始 transcript；
  当前已能通过 SWD 验证命令计数、TX 队列排空和 Scheduler heartbeat，但不能把
  桥接器输出当作稳定串口证据；
- G431 DWT 长时间周期、真实 IRQ 延迟、WCET/P95/P99、栈 high-water 和队列延迟
  的完整实机回归；当前只有基础 heartbeat、命令计数和 TX 队列排空证据；
- 当前 ordinary 源码全量重建的镜像尺寸/hash 与保留的 `release.sha256` 身份不一致；
  本轮选择不改写发布身份，需先完成 source/manifest 差异审查再恢复 ordinary
  release gate。
- 当前 `LCD_DIAG=1` fresh build 为 `31,832 B` Flash，低于 `36,864 B` 门禁；
  该结果仍只是 build/link evidence，不替代诊断镜像的板上安全验证。
- LiteTune 目标已完成独立构建、undefined-symbol 和静态 TX/service-owner
  symbol gates；普通目标的 ASCII CLI 条件编译隔离后，fresh ordinary 为
  Flash `34,928 B` / RAM `8,128 B`，hash 仍与受保护 manifest 不同。
- G431 safe-state backend 已导出 `g_efw_g431_safe_state`，记录动作计数、结果、
  TIM6/ADC1/DMA1 寄存器快照和 IRQ enable 状态，并由普通 `perf` 输出；当前没有
  探针，因此没有把这些字段写成实机观察结果。
- 新增 `tools/audit_g431_release.py`（隔离构建、source fingerprint、flags、hash
  对比、显式 candidate manifest）和 `tools/g431_hil.py`（probe/flash/SWD/UART/
  watchdog/soak metadata）；当前 HIL 运行返回 blocker，因为 `pyocd list` 无探针。
- Module/Scheduler/App descriptor 的最终统一和目标侧 Mailbox/Event/Pool 长期并发审计。
- Scheduler 的 Host 长期语义和 cycle-counter 接口已补齐；仍不能替代 G431
  实机 DWT 的 P95/P99、WCET、IRQ 延迟和栈 high-water 证据。

## 3.1 长期任务看板（2026-10-21）

这些任务是后续每次改动的验收主线，不把“编译通过”当作运行时完成：

1. **控制面不阻塞实时路径**（本轮进行中）：G431 文本 CLI 已使用固定 `1536`
   字节 TX 环形队列和 `HAL_UART_Transmit_IT()`；队列满返回 `EFW_ERR_BUSY`，并在
   `perf` 中暴露 `tx.queued/overflow/error`。通用 UART async adapter 现在复用
   EFW async 层的单 owner slot、`EFW_ERR_BUSY` 背压和终态释放契约；剩余工作是
   完成目标串口长时间回归。
2. **调度器活性与故障恢复**：G431 已增加 IWDG、reset reason、bounded fault
   history，并只在 Scheduler 完成完整周期后喂狗；历史 SWD feed-gate fault
   injection 已证明硬件复位和 history 保留。剩余任务是独立测试镜像中的不返回
   任务、串口异常/队列饱和动作验证，以及其它后端实现。
3. **边界压力与长期运行**：已增加安全的 test-only bounded CPU task 并完成
   SWD 状态触发的 deadline/budget miss 验证；诊断镜像现在另有 bounded TX burst
   和 ADC/Timer busy/cancel/error 注入命令，但 UART/HIL 执行证据、RX burst、
   超长/碎片命令和 24 小时 soak 仍待完成。所有压力任务必须有明确上限，不能把
   无限循环放入默认安全镜像。
4. **控制协议分层**：保留可读 ASCII CLI；LiteTune/Studio 的 Host parser 已按现有
   二进制帧完成版本、CRC、分片/粘包、重放和错误码回归（见
   `docs/EFW_LITETUNE_HOST.md`），仍不接入 G431，也不把 ASCII hex 当成二进制协议。
5. **目标证据闭环**：每次 target-visible 修改都要同时留下 ARM 门禁、镜像 hash、
   SWD readback、UART 原始 capture（或桥接器阻塞证据）和 heartbeat/perf 对照。

## 4. 里程碑与具体拆分

### M0：契约冻结与基线锁定

**目的：** 在继续改代码前，把现有行为和最终边界写成可执行契约。

任务：

- 建立 Module、Scheduler、App Runtime、生成 runtime 的所有权矩阵；
- 建立 Event、Channel、Mailbox、Pool 的并发/生命周期矩阵；
- 为状态、错误码、handle epoch、SAFE_STOP、borrowed pointer 写出正式定义；
- 为每一条定义绑定至少一个 Host 测试或静态断言；
- 锁定默认/Debug/Release/Sanitizer/feature-flag 的构建入口。

完成标准：

- `docs/EFW_FOUNDATION.md`、本文和公共头文件的定义一致；
- 不再出现“实现行为依赖注释猜测”的公开 API；
- 基线 CTest、ARM 语法检查和 aggregate build 可重复通过。

### M1：统一 Module / Scheduler / App Runtime

**核心决定：** 不再增加第三套任务描述。以现有
`efw_scheduler_task_descriptor_t` 作为 canonical execution descriptor，统一
任务的 name、callback、context、period、deadline、budget、criticality 和策略。

所有权：

- Module owner：拥有模块描述、生命周期回调和其静态任务描述内存；
- Scheduler owner：拥有运行时 slot、release 状态、统计、numeric task handle，
  只借用 Module/生成 runtime 的 descriptor；
- App Runtime owner：负责启动顺序、生成描述绑定和应用 fault owner，不再维护第二
  套隐式 poll loop；
- Generated runtime owner：提供任务/topic descriptor 和外部 buffer，不能直接
  绕过 EFW Scheduler/Event。

任务：

- 将 Module 的 `poll` bridge 从“包装回调 + 名称/索引反查”收敛到 canonical
  descriptor 注册；
- 明确一个 Module 是否允许多个 task、task 的 owner handle 和注销顺序；
- 让 Module 的 init/start/stop 只管理生命周期，Scheduler 只管理 release/执行；
- 将 generated task、topic、mailbox/channel 在配置阶段注册，FROZEN 后不可改变；
- 保留兼容 API，但全部转换到 canonical descriptor，新增测试覆盖迁移行为；
- 完成 Module fault、Scheduler fault、App fault 的责任边界和调用顺序。

当前实现：Studio v2 生成器通过 App Runtime 的 `efw_app_add_task()` 注册
canonical `efw_task_descriptor_t`（无 `efw_component_startup`、无 runtime
manifest、无 `efw_runtime.c` 成品），并由 `efw_generated_prepare/configure/start/
step/shutdown` 驱动。App Runtime 拥有这些 descriptor，`efw_app_stop()` 逆序注销；
Scheduler tick 仍是唯一 callback dispatcher，Module bridge 是另一条兼容组合但
不进入生成路径。F103 示例已迁移到 v2，uvprojx 编译 `efw_app.c`/`efw_slots.c`，
AC6 回归构建为 0 Error(s)；迁移前的 `generated/efw_runtime.c/.h` 已删除。

完成标准：

- 一个 Module task 只有一个 descriptor、一个运行 slot、一个统计来源；
- Module poll、Scheduler tick、generated tick 不会重复执行同一任务；
- 注册、冻结、启动、暂停、恢复、停止、注销、重新初始化均有 Host 回归；
- 新 manifest 路径的生成 runtime Host 回归与 EFW Scheduler/Event 使用相同
  注册、唯一 owner 和 payload-size 语义；旧 pump 路径仍作为兼容层单独验证。

### M2：并发模型、所有权和长期运行审计

任务：

- **Mailbox：** 定稿为“一发布者、多个只读 reader；clear/init 不得与 publish/read
  并发”的模型；明确 snapshot 一致性、sequence wrap、timestamp、overwrite 和
  `acquire/release` 或平台临界区语义；补充多 reader 一致性测试；
- **Event：** 定稿为多生产者由平台临界区串行化、单消费者 process；审计 head/tail
  长期环绕、队列快照、overflow 计数饱和、ISR post 和回调重入；
- **SPSC Channel：** 保持单生产者/单消费者，不允许第二生产者伪装成 ISR；验证
  acquire/release、计数环绕、clear 和 SAFE_STOP；
- **Pool：** 保留默认 O(1) caller-owned 模式；增加可选静态 allocation bitmap，
  让安全模式检测重复释放和释放未分配块；明确跨线程/ISR 使用必须由 owner 临界区
  包围；
- **外部 buffer：** 为 async request、Mailbox、Channel、Event、Pool 和 command
  output 写出“谁分配、谁保持、何时可复用、何时可释放”的表格；
- 为每种容器补充长循环、边界、饱和、失败回滚和错误后可复用测试。

完成标准：

- 不再声称支持未实现的 MPMC；
- Host 并发测试可以证明声明的模型，而不是泛化为任意并发安全；
- 所有 double-free、外部指针、错误初始化、生命周期越界均返回确定错误；
- 统计值不会因长期运行突然回绕成小值。

### M3：Scheduler 语义定稿与实时测量接口

正式定义：

- 有 time provider 时，每次 `tick` 只采样一次绝对时间；无 provider 时，使用
  `elapsed_ms` 累加虚拟绝对时间；所有比较使用 uint32 wrap-safe 半范围规则；
- 周期任务按绝对 release anchor 推进；一次 tick 最多执行一次；错过的周期计入
  `missed_releases`，不补跑历史周期；
- ISR/external release 只置一个 bounded pending 标志，不执行 callback、不查名字；
- start lateness、runtime、deadline lateness、budget overrun、jitter 和 policy
  action 的计算公式固定并写入测试；
- `SAFETY` 任务的 fault escalation、callback failure、deadline/budget 结果顺序固定；
- tick、enumerate、task-table write、fault callback 的重入和并发行为固定。

任务：

- 把上述定义转为边界测试：时间回绕、provider 切换禁止、注册时钟基准、暂停恢复、
  release pending、deadline/budget、long soak；
- 增加平台 cycle counter/WCET provider，不把 Host 纳秒基准误称为 MCU WCET；
- 为 G431 增加 DWT CYCCNT、IRQ entry/exit、task start/end、queue publish/consume、
  critical-section 最大时长采样；
- 规定统计采样本身的开销和禁用方式。

完成标准：

- Host 测试能逐项验证正式定义；
- G431 输出周期、最大值、P95/P99、deadline miss、queue latency 和临界区最大值；
- 测量工具不会改变被测实时路径的执行策略。

### M4：平台后端、watchdog 和 safe-state

后端层次：

1. **通用 bare-metal backend：** time、cycle、critical、barrier、ISR query、sleep、
   watchdog、safe-state 的 callback contract；
2. **STM32 backend：** PRIMASK/NVIC、DWT、SysTick、WFI、独立 watchdog/safe-state
   hook、DMA/IRQ forwarding；
3. **FreeRTOS/Zephyr backend：** 使用静态任务/队列和一个 EFW runtime pump，不为
   Module 创建线程；
4. **PREEMPT_RT Linux backend：** monotonic/absolute release、isolated runtime
   context、watchdog 和 trace 接口；
5. 各后端提供 fake/compile target；没有 SDK 的环境至少保持接口和 Host fake 可验证，
   不伪造“已在目标运行”的结果。

故障动作：

- 增加统一 fault action 接口：记录、暂停任务、进入 safe-state、喂/停止 watchdog、
  请求复位等动作由平台提供；
- fault owner 只在声明允许的上下文调用动作；不能在 ISR 做阻塞或格式化；
- safe-state 必须幂等、可重复调用、优先关闭危险输出；
- watchdog trip 与软件 fault history 保持可追溯关系。

完成标准：

- 所有故障路径都有“观察结果”和“平台动作”两个明确结果；
- SAFE_STOP 后 HAL/COMM/Sensor/Actuator 的命令屏障与 safe-state 动作一致；
- Host 可以用 fake backend 验证动作顺序，STM32 可以通过 GPIO/寄存器/串口证明动作。

当前进展（2026-10-21）：Host fake 已覆盖 safe-state 成功、重复调用和动作
失败后仍进入 SAFE_STOP；Scheduler/Module/App fault owner 已增加静态、单动作
路由，Host 回归验证动作顺序、触发掩码、action status 和 unsupported 结果；
F103 backend 已将 TIM3 PWM compare 清零、停止两个 PWM 通道并拉低方向/待机脚；
仓库 G431 backend 已停止 ADC DMA/TIM6 probe 并关闭对应 IRQ；G431 现在直接
配置 IWDG、捕获 RCC reset flags，并把 fault observer 记录到固定 `.noinit`
环。`WATCHDOG_TRIP` 通过停止喂狗实现，reset 仍接入 CMSIS
`NVIC_SystemReset`；历史板上会话已证明 watchdog feed、IWDG reset flag 和复位后
history 保留。

### M5：Debug/LiteTune 与文本控制面产品化

任务：

- 完成 `efw_cmd` 的 UART 接收/发送接入：RX IRQ/DMA 只复制或发布 bounded data，
  主循环/低优先级服务调用 `efw_cmd_feed()`；
- 在 G431 目标注册安全命令：
  `help`、`status`、`hal.list`、`adc.read`、`timer.status`、`timer.arm`、`perf`；
- `hal.list` 只读注册表；`adc.read` 只观测安全 ADC 通道；`timer.arm` 只触发
  one-shot timer，不驱动电机、继电器或 PWM；
- 为命令输出增加明确的同步/异步 buffer ownership，必要时接入静态 TX queue；
- G431 command-demo 已完成第一版静态 TX queue；仍需把 queue 满、HAL TX error、
  长输出和丢弃策略写成通用 async adapter 契约；
- Host/debug 的 LiteTune 可写参数能力已由独立 G431 诊断目标接入；每个参数显式
  注册并提供固定类型和边界，监控点默认只读。参数修改采用 staging → safe cycle
  commit，不能从命令回调直接写硬实时状态；目标串口和设备安全 owner 的 HIL 仍待
  完成。
- 添加 Host command protocol tests 和目标端串口脚本。

完成标准：

- Host 可以完整回归命令解析和命令失败行为；
- G431 串口终端可以执行上述命令并得到稳定输出；
- 命令执行不进入 Scheduler hard-real-time callback，不在 IRQ 解析字符串；
- LiteTune 的已宣称能力都有真实实现或明确错误码。

### M6：仓库内 G431 BSP 与安全实机验收

目标工程：

- 仓库内 `examples/stm32_g431_cmd_demo/` 已承接安全验证边界，包含 BSP、启动
  文件、linker、Makefile 和版本化目标说明；不再把 `/tmp/opencode/g431_lcd_probe`
  等临时探针当作当前 release；
- 只接入 USART1 PA9/PA10、ADC 安全通道、TIM one-shot、DWT 和安全 LCD 探针；
- DMA、NVIC、HAL callback forwarding 和 EFW platform backend 都由目标 BSP 明确拥有；
- 构建输出包含 ELF、BIN/HEX、MAP 和尺寸/栈报告；fresh build 已通过尺寸、
  undefined-symbol 和 opt-in image separation gates，仍待连接探针后的当前镜像
  HIL。`tools/g431_hil.py` 现在提供探针检查、受 manifest 保护的可选 flash、
  SWD readback、原始 UART capture、watchdog trigger 和 soak metadata。

实机顺序：

1. SWD 下载、复位、时钟和 SysTick；
2. UART 命令 prompt、回显、分段输入、错误命令；
3. `hal.list` 和 `status`；
4. ADC DMA `adc.read`，验证数值、busy、complete、error、cancel；
5. Timer one-shot `timer.arm/status`，验证完成、错误、取消和停止；
6. `perf` 输出 DWT 周期、WCET/P95/P99、IRQ/队列延迟、临界区和观测到的
   main-stack high-water 统计；
7. LCD 只显示测试结果和安全提示；
8. 明确记录未启用的电机、继电器、I2C、SPI 路径。

完成标准：

- UART capture 与 SWD request-object readback 互相印证；
- 所有测试都没有触碰危险执行器；
- 实测数据、编译尺寸、栈余量、板级复用和限制写入 `docs/archive/2026-10-21-efw-handoff.md`；
- 任何失败都能定位到 EFW、BSP、HAL、DMA/IRQ 或硬件连接层。

### M7：全量验证与发布门禁

门禁矩阵：

- Default / Debug / Release / NDEBUG；
- ASan/UBSan、可用时 TSan；
- GCC/Clang warnings、`-Werror`、aggregate `efw_all.c`；
- feature flags：全功能、无 HAL、无 Event、无 Scheduler、最小核心；
- deterministic fuzz、long soak、registry rollback、state-machine failure、pool
  ownership、Mailbox/Event concurrency；
- ARM GCC F103/G431 syntax/link；
- G431 DWT/WCET/RAM/Flash/stack 和 UART/ADC/Timer HIL。

发布前必须得到：

- 每项门禁的命令、环境、结果和已知限制；
- 没有把 Host 性能数字当作 MCU WCET；
- 没有把接口骨架或 fake callback 当作硬件完成；
- 文档、公共 API、测试和目标工程的行为一致。

## 5. 执行方式

- 后续工作按 M0→M7 连续推进；每完成一个里程碑再汇报，不因单个源文件修改
  就结束目标。
- 每个子任务都遵循：先写契约/失败测试 → 实现 → Host 回归 → 目标编译 → 更新文档。
- 可以并行做不互相依赖的 Host 测试、文档和构建矩阵，但不能并行修改同一所有权
  契约而不先合并语义。
- 遇到真实硬件不可访问、板级复用不确定、缺少 SDK/工具链等外部阻塞时才暂停；
  暂停时记录阻塞证据和下一条可继续的工作，不用临时假设伪造完成结果。
- 任何涉及电机、继电器、危险电源的验证必须先保持禁用，并单独确认后才能扩大范围。

## 6. 当前下一步

当前从 **M1 的统一执行模型审计**、**M5 的非阻塞控制面** 和 **M6 的 G431
命令垂直链路**开始。

M4 的第一轮 fault-action/backend 代码和 Host 回归已完成；剩余 M4 证据是
板上 safe-state GPIO/寄存器读回、reset/watchdog 的实际配置与故障历史策略，
这些不能用编译结果替代。

1. 保持 G431 TX queue 的 `BUSY/overflow/error` 证据，完成干净 UART capture，
   并完成独立 LiteTune 二进制的真实 UART/安全周期回归；
2. 对照现有 canonical Scheduler descriptor，列出 Module bridge 和 App Runtime
   的重复语义及测试缺口；
3. 在此基础上补 M2/M3 的并发、长期运行和 DWT 测量，并继续使用 bounded
   stress/watchdog test images；
4. 配置实际启用的 IWDG/reset reason/safe-state 证据；
5. 最后按 M4/M7 完成后端、安全动作和全量门禁。
