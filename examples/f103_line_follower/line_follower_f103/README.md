# F103 基础循线车（Studio 闭环示例）

这是一个刻意做小的 STM32F103C8T6 循线车案例，用来验证 EFW Studio 从蓝图到真实
CubeMX/Keil 工程的落地链路：

- 只做最基础的六路循迹差速修正，没有 PID、编码器闭环或姿态修正。
- 蓝图、组件绑定、检查、生成代码全部由 Studio 完成。
- CubeMX 工程创建、Keil 编译、下载仍然属于工程侧操作；本仓库同时附带了可编译的
  CubeMX/Keil 骨架，方便直接复现。

## 硬件与引脚（参考 `examples/zhixianxunji`）

| 功能 | 引脚 |
| --- | --- |
| 六路循迹 L3/L2/L1/R1/R2/R3 | PB15 / PA8 / PB14 / PA9 / PA10 / PA11 |
| 电机驱动 STBY | PA3 |
| 右电机方向 AIN1 / AIN2 | PA4 / PA5 |
| 左电机方向 BIN1 / BIN2 | PA6 / PA7 |
| 右电机 PWM | PB0 · TIM3_CH3 |
| 左电机 PWM | PB1 · TIM3_CH4 |
| 调试串口（未使用） | PB10 / PB11 · USART3 |
| 编码器（未使用） | PA0/PA1 · TIM2，PB6/PB7 · TIM4 |

六路循线传感器按参考工程配置为低电平有效。电机方向或左右轮接反时，修改
`Core/Inc/app_config.h` 的 `LEFT_MOTOR_SIGN` / `RIGHT_MOTOR_SIGN`。

## Studio 蓝图（循迹模块 + 控制模块）

```text
sensing 循迹模块
  task.init sense_boot ───────→ system.action sense_init
                                   └─ LineSensor_EfwInit
  task.tick sense_tick (10ms) → car.line_sensor line_sensor
                                   └─ LineSensor_EfwUpdate
       line_sensor.done ──────→ event.publisher publish_line
       line_sensor.mask ──────→ publish_line.payload
  publish_line ───────────────→ line_state (u8, latest)

control 控制模块（init_after: sensing）
  task.init boot ──────────────→ system.action car_init
                                   └─ MotorControl_EfwInit
  task.tick control_tick (10ms) → event.subscriber subscribe_line
       line_state ────────────→ subscribe_line
       subscribe_line.out ────→ car.line_control line_control
       subscribe_line.payload → line_control.mask
       line_control.done ────→ actuator.motor motor
                                   ├─ run  → Motor_EfwApply
                                   └─ stop → MotorControl_EfwStop
```

- 循迹模块有自己的 `SensingContext`，控制模块有自己的 `ControlContext`；
  两个模块不共享 C 全局变量。
- 模块之间只通过 `line_state` 话题传递 `u8` 循迹掩码。
- 控制模块收到掩码后，丢线停车；有线时按六路位置误差做最小差速修正，
  再把左右目标写进自己的 `ControlContext`。
- `LINE_DIFF_MAX` 设为 0 时，控制模块退化为左右同速直行。
- `task.init` 只提供一次性启动事件；真正的初始化代码在 `system.action`。
- 生成结果在 `generated/`，蓝图和布局分别在 `efw.json`、`layout.json`。

Studio 中的执行计划：

- 模块顺序：`sensing → control`
- 初始化顺序：
  - `sensing/line_sensor → sensing/sense_init`
  - `control/car_init → control/line_control → control/motor`
- 启动链：`init/sensing/sense_boot` 和 `init/control/boot`
- 任务周期：`task/sensing/sense_tick` 10 ms / `task/control/control_tick` 10 ms
- 周期任务按模块 `init_after` 顺序注册：`sensing` 的 tick 先于 `control`，
  控制模块在同一调度轮里读取刚发布的掩码，不读取上一周期数据
- 通道：`line_state`，u8，latest，发布者 `sensing`，订阅者 `control`
- 停机顺序：`control/motor → control/line_control → control/car_init → sensing/sense_init → sensing/line_sensor`

## 使用方式

1. **Studio**：打开 `examples/f103_line_follower/line_follower_f103`，在“检查与构建”
   中手动检查、预览、提交生成。修改蓝图后重新提交即可覆盖 `generated/`。
2. **Keil**：打开 `MDK-ARM/line_follower_f103.uvprojx`，直接 Build；下载仍由
   Keil/ST-Link 完成。
3. **CubeMX**：`line_follower_f103.ioc` 与参考工程使用同一组外设和引脚。重新生成
   时 `main.c` 的 EFW 调用位于 `USER CODE` 区域，不会被清掉；额外用户文件
   `Core/Src/sensing/line_sensor.c`、`Core/Src/control/*.c` 不会被 CubeMX 删除。

## 本仓库已完成的验证

- Studio `check_project`：通过，无诊断；执行计划与上图一致。
- Studio `generate.v2.preview/commit`：六份生成文件写入 `generated/`。
- Keil `UV4 -b`：`0 Error(s)`，生成 `line_follower_f103.axf` / `.hex`。
- 自动化测试：`tests/examples/test_f103_line_follower.py`。

编译和下载不属于 Studio 的职责；本示例把工程创建、编译、下载之外的蓝图编辑、
绑定、检查、生成全部交给 Studio。
