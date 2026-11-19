# 密室夺宝 STM32F103 循迹小车

本工程面向 STM32F103C8T6，已由 STM32CubeMX 6.9.0 和 STM32Cube FW F1 V1.8.7 生成，可直接用 Keil MDK-ARM 5 打开 `MDK-ARM/mishiduobao_f103.uvprojx`。

## 已实现功能

- 六路数字循迹，采用加权位置和 PD 差速外环。
- 左右轮各自使用编码器 PI 速度内环；直线目标相同时会自动补偿电机差异。
- TB6612 双路电机驱动，TIM3 CH3/CH4 输出 PWM。
- 左右正交编码器测速，OLED 以 CPS（每秒计数）显示速度。
- OLED 显示“警察”或“土匪”、运行状态、左右速度和四个按键说明。
- 按键一切换身份，按键二开始，按键三暂停，按键四执行 MCU 软件复位。
- LED 指示当前身份及运行状态，按键动作带短蜂鸣提示。
- USART3 按 VOFA+ FireWater 文本协议持续输出调试曲线。

## 引脚配置

- 六路循迹：PB14=L1，PB15=L3，PA8=L2，PA9=R1，PA10=R2，PA11=R3。
- OLED：PB8=I2C1 SCL，PB9=I2C1 SDA，默认地址 0x3C。
- 左编码器：PA0=TIM2 CH1，PA1=TIM2 CH2。
- 右编码器：PB6=TIM4 CH1，PB7=TIM4 CH2。
- 电机：PB0=TIM3 CH3/PWMA，PB1=TIM3 CH4/PWMB，PA4=AIN1，PA5=AIN2，PA6=BIN1，PA7=BIN2，PA3=STBY。
- 按键：PC13=身份，PC14=开始，PC15=暂停，PA2=复位，均为低电平按下。
- 指示：PA12=LED1，PA15=LED2，PB3=LED3，PB4=LED4，PB5=蜂鸣器。

## 上车前校准

所有需要现场调整的硬件极性仍集中在 `Core/Inc/app_config.h`；运行参数位于 `Core/Src/control/robot_context.c` 的 `@efw.property` 注释所绑定的源码赋值。

- 如果传感器压到黑线时输出高电平，把 `LINE_ACTIVE_STATE` 改成 `GPIO_PIN_SET`。
- 如果某侧电机前进方向相反，把对应 `LEFT_MOTOR_SIGN` 或 `RIGHT_MOTOR_SIGN` 改成 `-1`。
- 如果某侧编码器前进显示为负数，把对应编码器符号改成 `-1`。
- 根据编码器分辨率和场地调整基础目标 CPS、速度 PI，以及 `LINE_KP_CPS`、`LINE_KD_CPS`。建议先架空轮子核对方向，再在直线低速测试。

## 使用 VOFA+ 调整两轮速度

1. USB 转串口连接 PB10（USART3 TX）和 GND；PB11 接收脚不使用也可以不接。
2. VOFA+ 串口设置为 115200、8 数据位、1 停止位、无校验，并选择 FireWater 协议引擎。
3. 如果要在架空状态专门调两轮一致性，把 `Core/Inc/app_config.h` 中的 `SPEED_TUNE_STRAIGHT_MODE` 改成 `1`。此时会忽略循迹输入，并给左右轮相同目标速度。
4. 按按键二开始。VOFA+ 可直接选择 `left`、`right`、`targetL`、`targetR`、`pwmL`、`pwmR` 绘图。
5. 先确认前进时 `left` 和 `right` 都为正；如有一侧为负，修改该侧的 `ENCODER_SIGN`。
6. 调参顺序：先调 `SPEED_FF_NUM` 使稳定 PWM 大致合适，再逐步增加 `SPEED_KP_NUM` 提高跟随速度，最后增加 `SPEED_KI_NUM` 消除左右轮稳态偏差。若曲线快速振荡，减小 KP 或 KI。
7. 完成两轮标定后，把 `SPEED_TUNE_STRAIGHT_MODE` 恢复为 `0`，再调整循迹外环的 `LINE_KP_CPS` 和 `LINE_KD_CPS`。

串口每 100 ms 输出一行：

`left:实测左速,right:实测右速,targetL:左目标,targetR:右目标,pwmL:左PWM,pwmR:右PWM,line:循迹误差,role:身份,state:状态`

## 说明

规则要求的宝藏检测、取得宝藏后的持续声光提示、对手检测和迷宫路口决策，需要额外传感器及对应引脚；现有照片没有提供这些硬件接口，因此本版本只实现用户指定的循迹、身份切换、启停复位、OLED 和编码器功能。

## EFW Studio 蓝图

`efw.json` 是在 EFW Studio 中导入本工程后建立的可执行蓝图。CubeMX 生成的 HAL 初始化文件保留不变，应用层已按职责拆分为独立源码目录。当前蓝图表达了：

- `sensing` 模块：`sensor_service.c` 封装 MPU6050，`encoder.c` 管理双轮编码器；蓝图直接绑定初始化和采样边界函数。
- `control` 模块：`app.c` 负责上下文参数初始化、按键事件和兼容性编排；`robot_context.c` 管理运行时上下文，`robot_input.c` 管理按键消抖。
- `motion` 模块：`line_controller.c` 负责六路循迹误差和目标速度，`motor_control.c` 负责 PWM、方向和停车。
- `ui` 模块：`robot_ui.c` 负责 OLED、LED、蜂鸣器和显示格式化。
- `telemetry` 模块：`telemetry.c` 独立处理 USART3/VOFA 命令、接收中断和遥测输出。
- 模块内部节点绑定各目录中的 `*_Efw*` 函数；跨模块任务链通过模块的 `input_*`/`output_*` 事件端口投影，生成器会把端口还原为真实函数调用。

`efw.json` 现在显式建模初始化、1ms 后台服务、10ms 采集/控制/电机、1ms 命令与显示服务任务，以及每条任务链中的实际模块函数。跨模块 topic 使用单槽 latest-value mailbox，由各模块自己的 `task.tick` 通过 subscriber 的 `poll` 端口消费；六路 GPIO、TIM2/TIM4 编码器、TIM3 PWM、I2C OLED 和 USART3 FireWater 仍由这些源码函数内部的 HAL 调用完成。

工程已迁移到蓝图 v2。`MDK-ARM/mishiduobao_f103.uvprojx` 现在编译
`generated/efw_app.c` 与 `generated/efw_slots.c`，并加入工程根 `..`、`generated`
和 EFW include 路径；`Core/Src/main.c` 使用
`efw_generated_prepare(efw_platform_stm32_init)` → `efw_stm32_bsp_init()` →
`efw_generated_configure()` → `efw_generated_start()`，主循环调用
`efw_generated_step()`。生成代码通过 App Runtime 注册 canonical task
descriptor，不再包含 `internal/scheduler.h`。

迁移前的 `generated/efw_runtime.c/.h` 已删除，Keil 工程中也不再保留对应文件项；
仓库只保留当前 v2 生成器输出（`efw_app.c`、`efw_slots.c`、`efw_generated.h`、
`efw_slots.h` 及 IR/schedule 元数据）。最近的 AC6 回归构建为 0 Error(s)，
Program Size 为 Code=56268、RO-data=1364、RW-data=96、ZI-data=10768，在
F103C8 的 64 KiB Flash / 20 KiB RAM 范围内。该结果是编译/链接证据，不是实机
烧录或运行时证据。

尺寸说明：在同一台 Keil/AC6 上重新构建迁移前的 HEAD 源码，得到
Code=58996、RO-data=1092、RW-data=96、ZI-data=10504；因此仓库里旧的
`native-keil-ac6-build.log` 中 34514/846/20/6516 是更早源码/工具链的历史记录，
不是当前基线。v2 迁移把 Code 降低了约 2.7 KiB，RO-data 和 ZI-data 略增。
