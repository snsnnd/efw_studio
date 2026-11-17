# efw Windows HIL 主机环境状态（win-env）

- 主机: Windows 11 (10.0.26100), 用户 sdfg, 工作区 `D:\efw_studio`
- 记录时间: 2026-10-22 15:30 (+08:00)
- 约束遵守: 未向硬件烧写任何镜像；`release.sha256`（mtime 2026-10-21 00:57）与 `tools/g431_hil.py`（mtime 2026-10-21 18:27）均未修改；未安装/变更任何系统级驱动。

## 1. 依赖逐项状态

| 项 | 状态 | 版本/位置 | 备注 |
|---|---|---|---|
| uv | OK | 0.11.14, `C:\Users\sdfg\.local\bin\uv.exe` |  |
| .venv-win | OK | `D:\efw_studio\.venv-win` | `uv venv --python 3.12` → CPython 3.12.13 (uv 管理) |
| pyocd (venv) | OK | 0.46.0（27 个依赖含 pylink-square 1.7.0 / hidapi / pyusb） |  |
| pyserial (venv) | OK | 3.5 |  |
| ⚠ 用户级 pyocd | 存在干扰项 | 0.45.1, `C:\Users\sdfg\.local\bin\pyocd.exe` | 默认 PATH 中优先于 venv；`activate.ps1` 已用 PATH 前置屏蔽。**hw-test 必须先 dot-source activate.ps1** |
| ARM 工具链 (Windows) | OK | STM32Cube GNU 13.3.1+st.9: gcc 13.3.1 (20240614), binutils 2.42.0 | `C:\Users\sdfg\AppData\Local\stm32cube\bundles\gnu-tools-for-stm32\13.3.1+st.9\bin`，默认不在 PATH，activate.ps1 加入 |
| make (Windows) | 缺失 | `make` / `mingw32-make` 均不存在（where.exe 证据） | 由镜像脚本 `build_g431.ps1` 与 WSL 路径替代 |
| WSL2 工具链 | OK | Ubuntu-22.04 Running: GNU make, arm-none-eabi-gcc 10.3.1 (15:10.3-2021.07-4), sha256sum | D 盘经 /mnt/d 可见，旧开发环境仍在 |

`tools\win\verify_env.ps1` 实测通过（exit 0）：python 3.12.13 / pyocd 0.46.0 / pyserial 3.5 / arm-none-eabi-gcc 13.3.1 / nm / objcopy / size 均可调用；`pyocd list` 输出 `No available debug probes are connected`（硬件已拔，属预期）。

## 2. 探针可见性 — DEFERRED（硬件已拔，短期不接回）

勘察事实保留（2026-10-21 23:0x，硬件在位时）：

- **ST-Link** (VID_0483&PID_3748, 8&B0281F5&2&2): PnP 记录 `CM_PROB_PHANTOM`，`usbipd list` 无此设备 → 当时即未连接，未安装任何驱动（无必要，无设备）。
- **DAPLink** (VID_0D28&PID_0204, 序列号 4T_DAPLINK_): 物理插在 Windows 侧，但经 **usbipd-win**（服务运行中）共享并 **ATTACHED 到 WSL2**（`usbipd list` busid 8-2, STATE=Attached）。因此 Windows PnP 里只剩 `CM_PROB_PHANTOM` 旧记录；WSL2 内它是正常设备（此前 WSL 侧 HIL 记录即由此而来）。
- 接口构成（phantom 记录）: **MI_00 = CDC 串口**（"USB 串行设备 (COM5)"，实例 9&70E7446&1&0000）；**MI_02 = HID**（"USB 输入设备" / 供应商定义 HID 设备 A&C8C959E&0&0000，即 CMSIS-DAP 调试通道）。
- `Win32_SerialPort` 为空：Windows 侧无 COM 口（设备 attach 在 WSL2，COM 号只在 WSL 侧分配）。
- Eltima 虚拟串口对驱动（COM8<->COM13 方向）已安装但无活动虚拟口；它是 loopback 对，**不是**到 G431 的通路。
- `pyocd list`（venv 0.46.0, Windows 原生）原始输出: `No available debug probes are connected`（exit 0）。
- WSL 侧 .hil 记录（10-21 12:29Z/12:30Z/13:57Z）probe 步也全是 `No available debug probes are connected`。

**复现路径（未执行，需 lead/hw-test 决策 + 管理员）**: 硬件接回后，若 DAPLink 仍 attach 在 WSL2，Windows 侧不可见；要改在 Windows 用需 `usbipd detach`（WSL2 侧断开）+ Windows 本地 attach（需管理员，会抢占 WSL 侧设备，可能影响 WSL 内其他工作）。CMSIS-DAP 在 Windows 原生枚举通常需 WinUSB/供应商驱动，接回后先 `Get-PnpDevice` 取证再决定驱动动作。

## 3. 构建方式与产物哈希 vs manifest

**方式**: Windows 无 make → 采用 `tools\win\build_g431.ps1`（Makefile `all` 目标的**忠实镜像**：同一 CFLAGS/LDFLAGS/源文件顺序/size 预算，gcc 13.3.1；标注为镜像非替代品）。WSL make 路径（gcc 10.3.1）经 audit 工具验证可用，作为对照。

### 3.1 原生镜像构建（当前源码，隔离目录 `build-win-check`，未动旧 `build\`）

- size-check: **Flash 32468/36864 B, RAM 8108/8192 B — 均达标**
- 产物 vs `release.sha256`:

| 产物 | 实际 sha256 | manifest sha256 | 结果 |
|---|---|---|---|
| efw_g431_cmd_demo.elf | `746cc74325662c5c94e8822680553b9c92de7d85958a17b525e9d20f6a060d0f` | `c7b8a2ab198e1de0e5a638865a1ace4ded7a9d4de24b0b5e6c4cf3a4114cea2d` | MISMATCH |
| efw_g431_cmd_demo.bin | `a90a8403150de765a2e65c7bc2e77b76937a9e5e3ea3c68e89d5efc30bd0d2d7` | `3530d711ac3a991e2344282740e6c41d5b8fc805941a03b52dc35f01fb557b36` | MISMATCH |
| efw_g431_cmd_demo.hex | `e876bd8285a169c67d340ce21852ac6d506e18dc983aa78bdb23ec6ee770a891` | `c3d9449c2b853a1992d530f31e9d18f50d4f2ff9519361b60fd716902d17d39a` | MISMATCH |

### 3.2 WSL 干净审计构建（gcc 10.3.1，`.audit\g431-ordinary`）

- size-check: Flash 35056/36864 B, RAM 8128/8192 B — 达标；undefined-check: none；ordinary-symbol-check 通过
- 产物: elf `881ca5cd…a212831`, bin `dd8042a4…b3a028`, hex `40a9e749…5a77e` → 三项均 **MISMATCH**

### 3.3 旧 `build\`（证据，未改动）

- bin `611859ec…d3b8` / elf `3bf6f682…f42d` / hex `24bfa4cf…e01`（与 10-21 .hil 记录一致，manifest_match:false）
- **关键发现：旧 build\ 是过期增量构建** —— 最新 .o 时间戳 2026-10-21 12:13:24，而 **36 个源文件在其后仍被修改**（12:59–20:16，含 `efw/src/core/*.c`、`efw/include/**`、`Core/Src/main.c`、`STM32G431RBT6.ld` 等，见 git/文件 mtime 清单）。

### 3.4 结论

- 当前源码指纹（audit 口径, 210 文件）: `98a80c00f564374d16792624dca4b441207d9ef66f42d6f0874e4ea41e338195`
- `release.sha256` 与**当前源码**在任何已验证工具链（10.3.1 / 13.3.1）下的干净构建都对不上，且旧 build\ 也不等于 manifest → manifest 对应的是 **10-21 12:59 之前的旧源码状态**（并很可能使用了另一工具链版本）。当前无法复现 manifest；**manifest 未被修改**，重签/重发属 lead 决策。
- 工具链间差异（同源码 10.3.1 vs 13.3.1 哈希不同）属预期，进一步说明 manifest 绑定具体工具链版本。

## 4. audit_g431_release.py Windows 兼容性

- **原生 Windows 直接运行: 失败**（POSIX 依赖 = `make` 子进程）。证据（完整 traceback 已记录于本会话）:
  - `File "D:\efw_studio\tools\audit_g431_release.py", line 134, in main → build_result = run(command, target)` → `FileNotFoundError: [WinError 2] 系统找不到指定的文件。`（`make` 不存在）
- **包装**: `tools\win\run_audit_g431.ps1` —— 在 WSL2（有 GNU make + gcc 10.3.1）下运行**未修改的** audit 脚本，JSON 报告写回 `D:\efw_studio\.audit\g431-audit.json`。
- 实测: 退出码 **2**（manifest 不匹配语义），报告已生成；`protected_manifest_match: false`，报告含 source fingerprint / 展开后的 DEFINES/CFLAGS/LDFLAGS / 三件产物哈希比对。

## 5. UART 链路 — DEFERRED（硬件已拔）

勘察事实保留：

- DAPLink **MI_00 = CDC 串口**（Windows 原生枚举时为 COM5，phantom 记录为证）→ 这是到 G431 USART1 的控制台 UART 通路（DAPLink 板级接线，需硬件在位时最终确认）；**MI_02 = HID**（CMSIS-DAP 调试通道，非串口）。
- 硬件在位时该设备 ATTACH 在 WSL2 → COM 口只在 WSL 侧（/dev/ttyUSBx）出现；**Windows 侧无 COM 口**（Win32_SerialPort 空）。
- 当前结论: **Windows 侧 UART 通路缺失**（硬件已拔，双重原因）。后果：接回前无法跑 g431_hil.py 的 `--port` 控制台命令流程；可用的 HIL 手段只有 SWD flash + readback + watchdog trigger（且需探针先可见）。
- Eltima 虚拟串口对（COM8<->COM13）不是到 G431 的通路，不能替代。
- 若 lead 决定在 Windows 侧用 UART: 需要 DAPLink 以 Windows 本地方式枚举（usbipd detach+attach 或硬件直连且不再共享），届时 CDC 接口应出现 COM 口，再用 `--port COMx` 验证。

## 6. g431_hil.py Windows 兼容性

- 源码审查: 纯跨平台（subprocess + pathlib，无 POSIX-only 调用）；**无需包装、无需 patch**。
- 原生冒烟（2026-10-22 15:26, 记录 `.hil\g431-20261022T072604Z.json`）: `host=Windows-11-10.0.26100-SP0`，image 步 OK（sha256 611859ec…，manifest_match false），probe 步 blocked（无探针，硬件已拔），exit 2 —— 调用链在 Windows 原生工作。
- 前提: PATH 中须有 `pyocd` 与 `arm-none-eabi-nm`（activate.ps1 提供）。

## 7. 给 hw-test 的调用示例

```powershell
# 0) 激活环境（每次新会话都要；必须 dot-source）
. D:\efw_studio\tools\win\activate.ps1
pwsh -NoProfile -File D:\efw_studio\tools\win\verify_env.ps1   # 自检（exit 0 = 就绪）

# 1) 探针可见性（硬件接回后先跑这个）
pyocd list

# 2) 构建（原生镜像；-BuildDir 缺省 build，镜像 make all）
pwsh -NoProfile -File D:\efw_studio\tools\win\build_g431.ps1
pwsh -NoProfile -File D:\efw_studio\tools\win\build_g431.ps1 -BuildDir build-win-check   # 隔离验证

# 3) HIL（根目录 D:\efw_studio 下）
python tools\g431_hil.py --readback                       # SWD 读回（需探针 + lead 放行）
python tools\g431_hil.py --flash --image examples\stm32_g431_cmd_demo\build-win-check\efw_g431_cmd_demo.bin --allow-unmanifested
#   ^ 当前镜像不在受保护 manifest 中，必须显式 --allow-unmanifested，且仅 lead 放行后执行
python tools\g431_hil.py --port COM5 --baud 115200        # UART 控制台（需 DAPLink CDC 在 Windows 侧可见）
python tools\g431_hil.py --watchdog-test --watchdog-elf examples\stm32_g431_cmd_demo\build-watchdog-test\efw_g431_watchdog_test.elf

# 4) 审计（WSL 包装，exit 2 = 与 manifest 不匹配）
pwsh -NoProfile -File D:\efw_studio\tools\win\run_audit_g431.ps1
# 报告: D:\efw_studio\.audit\g431-audit.json
```

## 8. 暂缓项清单（DEFERRED — hardware unplugged，lead 2026-10-22 15:15 通知）

1. 探针可见性最终验证（`pyocd list` 出现 ST-Link/DAPLink）— 待硬件接回
2. DAPLink 在 Windows 侧的枚举/驱动确认（usbipd detach+attach 决策、WinUSB 驱动状态取证）— 待硬件接回 + lead 决策
3. COM 口出现确认与 `--port` 全链路 UART 验证 — 待硬件接回
4. SWD flash / readback / watchdog 实测 — 需 lead 放行（本任务禁止烧写）

## 9. 交付物

- `D:\efw_studio\tools\win\activate.ps1` — PATH 激活（venv + ARM 工具链，前置去重）
- `D:\efw_studio\tools\win\verify_env.ps1` — 环境自检
- `D:\efw_studio\tools\win\build_g431.ps1` — Makefile `all` 的 Windows 原生镜像构建脚本
- `D:\efw_studio\tools\win\run_audit_g431.ps1` — audit 脚本 WSL 包装（make 缺失的工作区）
- `D:\efw_studio\.venv-win` — pyocd 0.46.0 / pyserial 3.5 / CPython 3.12.13
- `D:\efw_studio\.audit\g431-audit.json` — 审计报告（WSL gcc 10.3.1 干净构建）
- `D:\efw_studio\examples\stm32_g431_cmd_demo\build-win-check\` — 原生镜像构建产物（3 件 + map）

## 10. WSL 与 Windows 并存（2026-11-13）

两套环境共用同一个工作区，互不删除：

| 资源 | WSL / Linux | Windows | 关系 |
| --- | --- | --- | --- |
| Python | `.venv`（`uv run` 在 WSL 里的默认环境） | `.venv-win` | 各自独立 |
| node_modules | 同一份 | 同一份 | 共享，需同时保留两平台的原生预编译包 |

- Windows 上 `uv run` 必须指向 `.venv-win`：`UV_PROJECT_ENVIRONMENT` 已由 `activate.ps1` 设置。不设置时 uv 会尝试改写 WSL 的 `.venv`，并因 `lib64` 符号链接报 `os error 5`。
- `tools/bridge.mjs` 与 `desktop/main.mjs` 在 Windows 下自动优先使用 `.venv-win\Scripts\python.exe`，因此 `npm run dev` / `npm start` 不依赖先激活会话。
- `node_modules` 内已同时存在 `@rollup/rollup-{linux-x64-gnu,linux-x64-musl,win32-x64-msvc,win32-x64-gnu}` 与 `@esbuild/{linux-x64,win32-x64}`。任一侧执行 `npm install` 会移除另一侧的原生包，恢复办法：
  - WSL 侧失效（`Cannot find module @rollup/rollup-linux-x64-gnu`）：在 WSL 里执行 `npm i`
  - Windows 侧失效：`npm i` 之后再执行 `pwsh -NoProfile -File tools\win\restore-linux-node.ps1`
- Windows 侧已补装 Playwright chromium-headless-shell 与 Electron 二进制；`tests/ui.test.mjs`、`npm start` 可直接运行。
