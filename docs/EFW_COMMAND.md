# EFW 命令交互

EFW 的命令交互是一个**传输无关的文本控制台**，不是 Studio UI，也不把
UART、USB 或 CAN 写死在核心里。它适合接在 UART 上，表现类似一个简单的
串口 `cmd`：

```text
efw> help
commands:
  help - list commands
  status - show EFW lifecycle
  echo [args...] - echo arguments
  adc - read adc
efw> status
state: RUNNING
epoch: 1
efw>
```

## 接入方式

应用提供静态行缓冲、静态命令描述表和输出回调：

```c
static char cmd_line[128];
static efw_cmd_shell_t cmd;

static const efw_cmd_descriptor_t commands[] = {
    { "adc", "read adc", app_cmd_adc, NULL },
};

static const efw_cmd_config_t config = {
    app_uart_write,
    NULL,
    commands,
    1,
    cmd_line,
    sizeof(cmd_line),
    "efw> ",
    1,
};

efw_cmd_init(&cmd, &config);
efw_cmd_prompt(&cmd);

/* 在主循环或低优先级控制任务中调用，不要在 IRQ 中调用。 */
efw_cmd_feed(&cmd, rx_data, rx_length);
```

`app_uart_write()` 必须在返回前完成发送，或复制/排队输入数据；不能保存
回调收到的指针。若使用 UART DMA，应由应用提供一个稳定的发送缓冲区和
发送完成状态，或把输出回调接到已有的串口发送队列。

G431 command-demo 的 `target_cmd_write()` 已接入一个调用方拥有的静态
`1536` 字节 TX 环形队列，并用 `HAL_UART_Transmit_IT()` 分段发送；队列满时
立即返回 `EFW_ERR_BUSY`，不会在 Scheduler 上下文等待 100 ms。这个保证属于
G431 target adapter，不改变通用 `efw_hal_uart_send()` 的同步 API 语义。

## 当前语法和边界

- 内置命令：`help`、`status`、`echo`。
- 应用命令使用静态 `efw_cmd_descriptor_t` 表注册；同名和内置命令名会被拒绝。
- 参数按空格或 Tab 分隔，最多 `EFW_CMD_MAX_ARGS` 个参数；暂不支持引号转义。
- 支持分段输入、CR/LF/CRLF、回显、退格和 DEL。
- 超过调用方提供的行缓冲区时丢弃当前行并报告错误，不执行半行命令。
- 命令执行发生在调用 `efw_cmd_feed()` 的上下文；因此命令不属于实时路径，
  不应从中直接修改实时任务表或绕过安全状态边界。

当前 G431 CLI 使用可读的 ASCII 字符串，便于人工调试；把字符转成 ASCII
十六进制并不会改善可靠性或实时性。需要机器通信时，应沿用 LiteTune 的独立
结构化二进制帧通道（同步字节、长度、类型/序号、payload、CRC），不要把
二进制帧和文本 CLI 混在同一解析器中。文本命令和 LiteTune 是两条独立的
控制面入口。
