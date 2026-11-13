# STM32G431 (CT117E-M4) Windows HIL 测试计划 — hw-test

- 版本: v1 (2026-10-21 23:2x +08)，作者: hw-test
- 目标: STM32G431RB (-t stm32g431rbtx)，UART 115200 8-N-1 (USART1 PA9/PA10)，提示符 "efw> "
- 工具: tools\g431_hil.py + .venv-win (pyocd + arm-none-eabi)，证据目录 examples\stm32_g431_cmd_demo\.hil\
- 报告: docs\HIL_RESULTS_WINDOWS.md

## 0. 硬门禁（全部满足才碰硬件）
- G1: 收到 lead 的 "HIL-GO" 消息。
- G2: 先读 tools\win\ENV_STATUS.md 最新内容，确认 win-env 结论为可用（venv/pyocd/工具链）。若未完成 → 报告 lead blocked，不继续。
- G3: manifest 决策（见 §2）。当前 build 产物与 release.sha256 三者全不匹配，--flash 默认会被 manifest-gate 拦截；无 lead 决策不烧写。
- G4: 板卡上电、探针在位（以 pyocd list 实际输出为准）。

## 1. Phase 0 — 环境与探针核验（只读，不烧写）
1. 激活 .venv-win: tools\win\activate.ps1（PATH 含 pyocd + arm-none-eabi-*）。
2. 版本落记录: pyocd --version; arm-none-eabi-gcc --version; python --version; python -c "import serial"（pyserial 是否可用）。
3. pyocd list → 记录探针。预期候选（来自 USB 注册表扫描 tools\_dsh_devscan2/3.out，实际以 pyocd 为准）:
   - DAPLink: VID_0D28&PID_0204, 序列号 4T_DAPLINK_（复合设备 MI_00/MI_02，历史会话用此探针）
   - ST-Link: VID_0483&PID_3748
   - 两枚探针同时在线 → 记录歧义风险（g431_hil.py 未传 --probe）；若 pyocd 因此报错，停手报 lead，不自行改脚本。
4. COM 口枚举（Win32_SerialPort / USB CDC 接口）。上次扫描未见物理 COM（仅有 ELTIMA 虚拟 COM8<->COM13）→ 预备 SWD-only 场景。
5. build 产物复核: Get-FileHash (SHA256) + 大小 + LastWriteTime，对照 release.sha256，结果写入报告。

Phase 0 成功判据: 工具链与 pyocd 可用；≥1 枚探针被 pyocd 识别；哈希/版本全部落记录。

## 2. Phase 1 — manifest 门禁（当前状态 = MISMATCH，需 lead 决策）
- release.sha256 期望:
  - ELF  c7b8a2ab198e1de0e5a638865a1ace4ded7a9d4de24b0b5e6c4cf3a4114cea2d
  - BIN  3530d711ac3a991e2344282740e6c41d5b8fc805941a03b52dc35f01fb557b36
  - HEX  c3d9449c2b853a1992d530f31e9d18f50d4f2ff9519361b60fd716902d17d39a
- 实测（2026-10-21 23:1x +08，Get-FileHash，文件时间戳 2026-10-21 12:13:25）:
  - ELF  3bf6f6825a21a3a0cbdda8ec6374f1c914f429779b8441427c369f5fd880f42d  (170088 B)
  - BIN  611859ec13759154fa49aa12e92ff6d0404d92380ec86692683c8ef4541bd3b8  (33776 B)
  - HEX  24bfa4cf8f74a49ee83dbc779a89cbc75b4b4aca0e15504a4fe8fc735b3e6e01  (95111 B)
- 结论: 三者全部不匹配（与 WSL 历史 .hil 记录中 manifest_match:false 一致）。g431_hil.py --flash 会停在 manifest-gate (status=blocked, exit 2)。
- 决策分支:
  - A: lead 明确批准"当前 611859ec… 镜像可作为 reviewed candidate 烧写" → 加 --allow-unmanifested，报告中原样引用批准。
  - B: lead 决定等 manifest 一致镜像（由 code-audit 用 tools\audit_g431_release.py 做隔离重建比对/复核）→ 本次仅可做 SWD-only 读回（不烧写）。
  - C: 无决策 → 停手等待，不动硬件。
- watchdog test（WATCHDOG_TEST=1 镜像 + --watchdog-test 经 SWD 写 0x57444754）: 未经 lead 明确批准不执行，且该镜像不在 manifest 内。

## 3. Phase 2 — 烧写 + SWD 读回（核心证据）
- 有 COM 口:  python tools\g431_hil.py --port COMx --flash --readback
- 无 COM 口:  python tools\g431_hil.py --flash --readback
- （仅需烧写前基线/不烧写: python tools\g431_hil.py --readback）
- 工具内部顺序（安全门）: image 哈希 → manifest-gate → pyocd list 探针 → pyocd flash → read32 vector(4 words @0x08000000) → nm 定位 g_efw_g431_safe_state → read32 7 words →（有 --port 时）SWD reset → boot 窗口读 "efw> " 提示符 → 7 条命令 → 原始字节全程落 .hil\*.uart.bin。
- 成功判据:
  * manifest-gate: ok（或记录在案的 A 分支批准）
  * probe: ok（≥1 探针）
  * flash: ok（pyocd rc=0）
  * vector 4 words: word0(SP) ∈ 0x20000000–0x20007FFF；word1(reset) 为奇数且 ∈ 0x08000000–0x08007FFF；4 words 均非 0xFFFFFFFF/0x00000000
  * g_efw_g431_safe_state 7 words 可读（returncode=0），字段序: count, last_status, tim6_cr1, adc1_cr, dma1_ch1_ccr, tim6_irq_enabled, dma1_ch1_irq_enabled；fresh boot 预期 count=0；原始值全部落报告
  * 如实标注: 烧写后立即读回是 RAM 冷态，不能证明 safe-state action 已执行；运行时证据以 perf 输出为准。

## 4. Phase 3 — UART 控制台验证（仅当有 COM 口）
- 单条命令即完成 SWD reset + 提示符校验 + 命令序列 + 原始捕获；工具默认命令序（README 顺序）: help, status, hal.list, perf, adc.read, timer.arm 1000, timer.status；boot 窗口 1.0 s、响应窗口 0.35 s。
- 成功判据:
  * boot 窗口出现 "efw> "
  * help 列出 8 条命令；status/hal.list 输出完整
  * perf 含: WCET 观察、错误计数、P95/P99 直方图上界、UART ring 队列延迟、TX 队列深度/溢出/错误、主栈高水位、IWDG 状态、Scheduler fault 摘要、safe-state 动作与 TIM6/ADC1/DMA1 寄存器读回快照
  * adc.read: PENDING → COMPLETE（完成行可能落在后续命令的读窗口，以原始捕获解析为准）
  * timer.arm 1000: PENDING；其后的 timer.status 显示 COMPLETE（约 1000 us）
  * 无 IWDG 复位: perf 的 reset_flags 无新增 IWDGRSTF，boot 横幅只出现一次
- COM 在但无提示符: 保留原始捕获；--boot-seconds 2.5 重试一次并记录；仍失败 → 报告标注「UART 控制台未验证」（SWD 证据仍有效）。
- 无 COM 口: SWD-only 路径，报告必须明确标注「UART 控制台未验证」。

## 5. Phase 4 — 可选扩展（仅在 lead 批准后进行）
- 边界覆盖第二轮: --commands "adc.read,adc.read,timer.arm 1000,timer.arm 1000,timer.status,timer.arm 0,timer.arm 70000,perf"
  （连续发送覆盖 EFW_ERR_BUSY 边界；0/70000 为越界，预期被拒并记录响应）
- soak: --soak-seconds / --soak-interval 周期性 perf。
- watchdog test: 单独审批项，另列。

## 6. 证据与报告
- 证据: .hil\*.json（每步 status/detail）+ .hil\*.uart.bin（原始字节）+ pyocd 版本与 list 输出 + perf 完整文本（若 UART 可用）。
- 报告 docs\HIL_RESULTS_WINDOWS.md 必含: 日期（UTC+8 与 UTC）、主机/工具链版本、镜像哈希与 manifest 比对及 lead 决策引用、每步 status、vector 与 safe-state 7 words 原始值及解读、关键 perf 数据、异常与处置、"未测项"清单。
- 最终 status: passed / blocked / failed（与 .hil JSON 的 status 字段一致）。

## 7. 失败处置与保现场（立即停手）
- 触发: 烧写失败 / 无提示符 / 看门狗复位 / 读回不符 / 探针丢失 / 哈希或 manifest 变化。
- 动作:
  1. 立即停当前步骤；不删 .hil 任何文件；不 make clean；不重烧"修复"；不改源码/manifest。
  2. 疑似看门狗复位: 先跑一次 readback-only（python tools\g431_hil.py --readback，不烧写）保全 reset flags / safe-state 现场，再报告。
  3. 烧写失败: 记录 pyocd 完整输出；若提示探针歧义，停手报 lead 选择探针，不自行改工具参数。
  4. 立即 send_message lead: 最终 status（passed/blocked/failed）+ 证据文件路径 + 关键数据（镜像哈希、safe-state 读回值、perf 亮点、异常）。
- 纪律: 每个硬件步骤结果必须落到 JSON 记录或报告；禁止口头结论。

## 8. 约束重申
- 未经 lead 明确批准: 绝不 --allow-unmanifested、绝不烧非 manifest 镜像。
- 不改源码、不改 manifest；疑似代码 bug → 记录证据交 lead（由 code-audit 确认）。
- 等待 HIL-GO 期间不碰硬件（不做 pyocd list/flash/reset/COM 打开等任何硬件交互）。
