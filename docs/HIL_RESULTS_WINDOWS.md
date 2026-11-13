# G431 HIL 结果报告 (Windows) — hw-test

- 最终状态: **未执行**（硬件已拔除，HIL-GO 无限期推迟；截至本骨架建立时未进行任何硬件操作）
- 说明: 本文件为结果报告骨架，HIL-GO 到达后按 docs\HIL_TEST_PLAN_WINDOWS.md (v1) 执行并逐节填数。
  执行前禁止填写任何硬件结论；执行后每节必须与 .hil JSON 记录一致，禁止口头结论。

## 1. 执行信息
- 执行日期/时间 (UTC+8 / UTC):
- 执行者: hw-test
- 主机:
- 环境: .venv-win 激活方式 / ENV_STATUS.md 结论摘要:
- 工具链版本:
  - pyocd:
  - arm-none-eabi-gcc:
  - python:
  - pyserial (版本/可用性):
- manifest 决策 (lead 批准语原文引用, 分支 A/B):

## 2. 探针与 COM
- pyocd list 原始输出:
- 探针身份 (VID/PID/序列号, 双探针时选哪枚):
- COM 口 (DAPLink MI_00 CDC / 其他; 端口号):
- 本次路径: 全链路 (--port COMx --flash --readback) / SWD-only (--flash --readback)

## 3. 镜像与 manifest 比对
| 产物 | 实测 SHA-256 | manifest 期望 | 匹配 |
| --- | --- | --- | --- |
| build\efw_g431_cmd_demo.bin | | 3530d711ac3a991e2344282740e6c41d5b8fc805941a03b52dc35f01fb557b36 | |
| build\efw_g431_cmd_demo.elf | | c7b8a2ab198e1de0e5a638865a1ace4ded7a9d4de24b0b5e6c4cf3a4114cea2d | |
| build\efw_g431_cmd_demo.hex | | c3d9449c2b853a1992d530f31e9d18f50d4f2ff9519361b60fd716902d17d39a | |

- 镜像大小 / LastWriteTime:
- 规划期基线实测 (2026-10-21 23:1x +08, 仅作比对参照、非本次执行证据): BIN 611859ec13759154fa49aa12e92ff6d0404d92380ec86692683c8ef4541bd3b8 / ELF 3bf6f6825a21a3a0cbdda8ec6374f1c914f429779b8441427c369f5fd880f42d / HEX 24bfa4cf8f74a49ee83dbc779a89cbc75b4b4aca0e15504a4fe8fc735b3e6e01
- 与基线是否一致 (不一致须说明重建/变更历史):

## 4. 步骤 status (与 .hil JSON 一致)
| step | status | 关键 detail |
| --- | --- | --- |
| image (hash) | | |
| manifest-gate | | |
| probe | | |
| flash | | |
| readback (vector) | | |
| readback (safe-state) | | |
| uart (prompt/commands) | | |

- .hil JSON 记录文件 (路径):
- 原始 UART 捕获文件 (路径):
- 最终 status (passed / blocked / failed):

## 5. SWD 读回
- vector 4 words @0x08000000 (hex):
- g_efw_g431_safe_state 7 words (符号地址 + hex):
- 逐字段解读 (count / last_status / tim6_cr1 / adc1_cr / dma1_ch1_ccr / tim6_irq_enabled / dma1_ch1_irq_enabled):
- 声明: 烧写后立即读回为 RAM 冷态, 不证明 safe-state action 已执行; 运行时证据以 perf 为准。

## 6. UART 控制台 (如执行)
- 提示符确认 ("efw> "):
- 命令响应摘要 (help / status / hal.list / perf / adc.read / timer.arm 1000 / timer.status):
- 关键 perf 数据:
  - WCET 观察 (command/IRQ/critical/ADC/timer):
  - 错误计数:
  - P95/P99 直方图上界:
  - UART ring 队列延迟:
  - TX 队列深度/溢出/错误:
  - 主栈高水位:
  - IWDG 状态 (active/reset/feed):
  - Scheduler fault 摘要:
  - safe-state 动作与 TIM6/ADC1/DMA1 寄存器读回快照:
- adc.read PENDING → COMPLETE:
- timer.arm 1000 → timer.status COMPLETE:
- 是否有新增 IWDG 复位 (reset_flags / boot 横幅次数):
- 若未执行, 本节标注: **UART 控制台未验证** (SWD-only)

## 7. 异常与处置
| 时间 | 异常 | 证据 (文件/行) | 处置 (停手/保现场/上报) | lead 决策 |
| --- | --- | --- | --- | --- |

## 8. 未测项 (必须列全)
- (例: watchdog test 未执行 / 边界命令未执行 / LCD-diag 镜像未涉及 等)

## 9. 结论
- 最终 status:
- 结论摘要 (2-4 句, 与证据一致, 无超证据声明):
- 证据文件清单 (相对路径):
