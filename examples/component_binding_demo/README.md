# Component Binding Demo

这个案例展示组件语义由注册表固定，函数实现由源码提供：

| 组件 | 函数 | 解析结果 |
| --- | --- | --- |
| `sensor.custom` | `read_temperature(SensorContext *ctx)` | 输出 `value: data/f32`，访问 `scale` 和 `last_value` |
| `processor.custom` | `scale_temperature(float raw)` | 输入 `raw: data/f32`，输出 `out: data/f32` |
| `actuator.custom` | `write_temperature(float value)` | 输入 `value: data/f32`，返回值必须是 `void` |

周期任务启动传感器；同步数据边自动驱动后续函数：

```text
task1.tick
  -> sensor1.run
sensor1.value
  -> processor1.raw
processor1.out
  -> actuator1.value
```

数据链是函数签名驱动的：

```text
sensor1.value (f32)
  -> processor1.raw (f32)
  -> processor1.out (f32)
  -> actuator1.value (f32)
```

传感器函数的第一个记录类型指针是组件上下文，不会生成数据输入端口：

```c
typedef struct SensorContext {
    float scale;       // 组件配置：函数读取
    float last_value;  // 运行时状态：函数写入
} SensorContext;

float read_temperature(SensorContext *ctx)
{
    float raw = 23.5f;
    ctx->last_value = raw;
    return raw * ctx->scale;
}
```

选中 `sensor1` 后，右侧属性栏会显示 `scale` 的读取和 `last_value` 的写入访问。

执行“生成”后，`generated/main.c` 会初始化 `SensorContext`，并生成：

```c
float sensor1_value = read_temperature(&sensor1_context);
float processor1_out = scale_temperature(sensor1_value);
write_temperature(processor1_out);
```

## 修改验证

只修改 `components.c` 中的函数体，`efw.json` 不需要改，重新分析仍然通过。

如果把 `scale_temperature(float raw)` 改成 `scale_temperature(int raw)`，解析器会把 `processor1.raw` 刷新为 `i32`，然后报告它与 `sensor1.value` 的 `f32` 连线不匹配。

如果把 `write_temperature` 改成返回 `int`，组件绑定会报告执行器函数必须返回 `void`。
