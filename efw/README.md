# EFW

嵌入式固件框架：C11、静态分配、无动态内存。按能力分层，层与层之间只通过 handle 与 ops 表交互。

```
core       生命周期、注册表、模块、调度器、事件、通道、依赖
io         HAL / COMM 注册表、STM32 HAL 适配、异步 IO
devices    Sensor / Actuator 注册表与内置驱动
compute    算法注册表与 PID / 滤波 / 估计器
logic      状态机
tools      命令台、调试与 LiteTune
platform_host  宿主仿真（仅测试/PC 使用，不进固件）
```

## 构建与测试（宿主）

```bash
cmake -S efw -B build/efw
cmake --build build/efw -j4
ctest --test-dir build/efw --output-on-failure
```

所有层以 `-Wall -Wextra -Wpedantic -Werror` 编译，告警即失败。

## 两种使用方式

### 1. 应用模式（推荐）

`efw_app_*` 负责生命周期推进，用户只写模块 `poll`。

```c
static efw_app_t app;
static efw_module_handle_t control_handle;

static efw_status_t app_setup(void)
{
    /* prepare 内部会 efw_init()：必须最先调用，此后才允许注册对象 */
    efw_status_t s = efw_app_prepare(&app, efw_platform_host_init);
    if (s != EFW_OK) return s;

    s = efw_hal_registry_init();
    if (s != EFW_OK) return s;
    s = efw_comm_registry_init();
    if (s != EFW_OK) return s;
    s = efw_sensor_registry_init();
    if (s != EFW_OK) return s;
    s = efw_actuator_registry_init();
    if (s != EFW_OK) return s;

    /* 这里是唯一允许 register / get_handle / bind 的窗口 */
    s = efw_app_add_module(&app, &control_module, &control_handle);
    return s;
}

int main(void)
{
    if (app_setup() != EFW_OK) return 1;
    if (efw_app_start(&app) != EFW_OK) return 1;
    for (;;) {
        if (efw_app_step(&app) != EFW_OK) break;  /* 硬件上由定时器/主循环驱动 */
    }
    return efw_app_stop(&app) == EFW_OK ? 0 : 1;
}
```

### 2. 纯库模式

不使用 app 时，自己调用 `efw_init()` 和需要的层 `*_registry_init()`，然后注册并取 handle。此时生命周期停在 `CONFIGURING`，业务读写仍然可用。

## 必须遵守的顺序

```
efw_app_prepare / efw_init
  -> 各层 registry_init
    -> register
      -> get_handle
        -> add_module
          -> app_start
            -> app_step ...
              -> app_stop
```

`efw_app_prepare()` 会重置 core 注册表，**必须先 prepare 再注册**；反过来注册会丢。

## handle 生命周期

- 只在配置期用 `*_get_handle(name, &handle)` 取 handle。
- 运行期只使用 `*_handle(...)` API；库内已无常驻的按名称读写入口。
- `efw_init()` / `efw_app_prepare()` 会使 epoch 自增，**此前取得的 handle 全部失效**，缓存了 handle 的应用应重新取。

## 设备绑定与多 IO

`efw_device_base_t` 提供一个主 IO 和若干附加 IO：

```c
static const efw_sensor_ops_t encoder = {
    .base = {
        .name = "encoder",
        .kind = EFW_DEVICE_KIND_SENSOR,
        .io = 0u,               /* 主 IO：配置期填入 HAL/COMM handle */
        .extra_io_count = 1u,   /* 附加 IO 个数，上限 EFW_MAX_DEVICE_EXTRA_IO */
        .extra_io = { 0u },     /* B 相、中断脚等 */
        .ctx = &encoder_ctx,
        .init = encoder_init,
    },
    .type = EFW_SENSOR_ENCODER,
    .read = encoder_read,
};
```

注册时会依次校验主 IO 与 `extra_io` 的数量、非零、句柄 tag，并为每个 IO 建立 HAL/COMM 依赖边；任一失败则整台设备注册失败、依赖回滚。纯软件设备把 `io` 和 `extra_io_count` 留零即可。

附加 IO 数量可在编译期覆盖：

```c
-DEFW_MAX_DEVICE_EXTRA_IO=3
```

## 状态门禁

哪些操作在哪个生命周期状态下允许、失败返回什么错误码，见
[`include/efw/core/lifecycle.h`](include/efw/core/lifecycle.h) 顶部的操作 × 状态矩阵。最常踩的两条：

- `SAFE_STOP` 是终态，只允许停机类操作（stop / disable / reset / close）；恢复运行要重新 `efw_app_prepare()`。
- 配置期之外调用 `register` / `get_handle` / `bind` 返回 `EFW_ERR_FROZEN`，运行期业务读写返回 `EFW_ERR_NOT_READY` 则说明还没初始化。

## 配置与裁剪

所有编译期开关集中在 [`include/efw_user_config.h`](include/efw_user_config.h)，默认全部注释（等同全功能）。取消注释并改值即可裁剪：

```c
#define EFW_ENABLE_COMM 0                       /* 不用通信层 */
#define EFW_ENABLE_ALGO_ATTITUDE_COMPLEMENTARY 0  /* 不做姿态解算 */
```

没写出来的宏沿用 [`include/efw/core/config.h`](include/efw/core/config.h) 的默认值，所以配置文件只写改动项即可——`efw_studio` 生成配置时也只输出这几行。多工程或自动生成时用 `-DEFW_USER_CONFIG="my_config.h"` 指向工程自己的文件，库内文件保持不动。

关掉一个模块等于把它的代码从编译单元里移除：不占 ROM/RAM，也没有运行期开销。
CMake 路径会保留源文件参与编译，但每个模块的 `.c` 内部用同一组 `EFW_ENABLE_*`
宏包住全部实现，因此禁用后同样不产生代码/数据。也可以直接用
`cmake -DEFW_ENABLE_COMM=0 -DEFW_BUILD_TESTS=OFF ...`：CMake 会把显式传入的
模块/驱动级 `EFW_ENABLE_*` 变量作为编译定义传给所有 EFW 目标。注意：
功能裁剪与测试套件互斥（测试覆盖所有模块，配置阶段会报错要求关闭测试）；
调试模块仍由 `EFW_ENABLE_DEBUG_BUILD` 激活，`EFW_ENABLE_DEBUG*` 不作为
CMake 变量转发。

## Keil / 裸机

只把 `src/efw_all.c` 加进工程，用 `EFW_ENABLE_*` 宏裁剪模块；未启用的模块不会进入编译单元。CMake 工程不使用聚合入口，而是编译分层静态库；禁用模块的实现由各 `.c` 内部的 `#if` 剔除。

**目标内核**：Cortex-M3 / M4 / M7（ARMv7-M 及以上）。Cortex-M0/M0+ 不支持——它没有原生原子指令，C11 原子操作会退化为 `__atomic_*` 库调用，而 Keil bare-metal 运行时不提供这些符号，链接会失败。`config.h` 会在编译期直接报错说明这一点。

**已验证配置**（ARM Compiler 6.21 / armclang，`-std=c11 -Wall -Wextra -Werror`）：

| 目标 | 配置 | 结果 |
|---|---|---|
| Cortex-M4 | 全功能 | 编译通过，零告警 |
| Cortex-M3 | 全功能 | 编译通过，零告警 |
| Cortex-M4 | 量产精简（关 COMM/ACTUATOR/ALGORITHM/STATE_MACHINE） | 编译通过，零告警 |
| Cortex-M4 | 最小（再关 SENSOR/EVENT/MODULE/SCHEDULER/COMMAND/ASYNC_IO） | 编译通过，零告警 |

**尺寸**（`fromelf`，链接时保留全部已编译代码，属于上限；实际工程还会回收未引用段）：

| 配置 | 关闭的开关 | Code | RO | RW | ZI | ROM | RAM |
|---|---|---|---|---|---|---|---|
| 全功能 | — | 68,752 | 450 | 296 | 8,804 | ≈67.9 KB | ≈8.9 KB |
| 量产精简 | COMM / ACTUATOR / ALGORITHM+ALGO_* / STATE_MACHINE | 46,878 | 20 | 140 | 7,628 | ≈46.0 KB | ≈7.6 KB |
| 最小 | 上述 + SENSOR 及驱动 / EVENT / MODULE / SCHEDULER / COMMAND / ASYNC_IO | 10,322 | 6 | 56 | 2,580 | ≈10.1 KB | ≈2.6 KB |

**各项的 Code 占用**（以全功能 68,752 B 为基准，单独关闭该项测得的差值；存在少量共享代码，逐项相加会略大于总量）：

| 开关 | 省下 | 开关 | 省下 |
|---|---|---|---|
| `EFW_ENABLE_SCHEDULER` | 11,960 | `EFW_ENABLE_MODULE` | 11,752 |
| `EFW_ENABLE_ASYNC_IO` | 6,080 | `EFW_ENABLE_ALGO_ATTITUDE_COMPLEMENTARY` | 5,780 |
| `EFW_ENABLE_ALGORITHM`（注册表） | 4,376 | `EFW_ENABLE_ALGO_PID` | 3,728 |
| `EFW_ENABLE_COMMAND` | 3,896 | `EFW_ENABLE_ACTUATOR_MOTOR` | 3,512 |
| `EFW_ENABLE_SENSOR`（5 个驱动合计） | 3,392 | `EFW_ENABLE_EVENT` | 3,224 |
| `EFW_ENABLE_COMM` | 2,296 | `EFW_ENABLE_ACTUATOR`（注册表） | 2,240 |
| `EFW_ENABLE_SENSOR`（注册表） | 2,032 | `EFW_ENABLE_STATE_MACHINE` | 1,896 |
| `EFW_ENABLE_ALGO_RAMP` | 720 | `EFW_ENABLE_ALGO_MOVING_AVG` | 624 |
| `EFW_ENABLE_ALGO_LOW_PASS` | 472 | `EFW_ENABLE_ALGO_ENCODER_SPEED` | 432 |

> 姿态互补滤波单项最大（5,780 B），因为它调用 `sinf/cosf`，会把浮点数学库一起拉进来；不做姿态解算就别开。
> `EFW_ENABLE_HAL_STM32` 在无 STM32 SDK 的探针里编译为 0 字节，真实工程占用取决于所用 HAL 外设。

> 参考：STM32F103C8（64KB Flash / 20KB RAM）可用「量产精简」或更小的组合；全功能（≈68 KB ROM）放不下。

## 目录

```
include/efw   公共头文件（应用只包含这里）
src           实现与 internal 头
tests         宿主契约/边界/聚合测试
examples      宿主示例
```
