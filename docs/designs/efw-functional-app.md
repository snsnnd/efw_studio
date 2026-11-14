# EFW 函数式应用组装

> 状态：第一版已实现。接口位于 `efw/include/efw/app/runtime.h`，测试为
> `efw/tests/efw_functional_app_test.c`，Host 示例为
> `efw/examples/functional_app.c`。

## 1. 目标与范围

让普通 C 应用在一个 `app_setup()` 中调用函数完成组装，不必手写模块数组、
Scheduler bridge 或全局生命周期转换。模块仍使用普通回调和静态 context。

第一版只实现：准备应用、添加模块与周期、声明依赖、启动、推进、停止。
业务数据使用现有 Mailbox/Channel 等对象，通过模块自己的有类型函数连接。
不引入通用端口、字符串连线、对象工厂、动态分配或代码生成器。

## 2. 使用方式

```c
static efw_app_t app; /* 必须零初始化，并保持有效直到应用停止。 */

static efw_status_t app_setup(void)
{
    efw_status_t s;
    s = efw_app_prepare(&app, board_platform_init);
    if (s != EFW_OK) return s;

    /* 初始化共享数据，并用模块自己的有类型接口接入 context。 */
    s = efw_mailbox_init(&samples, &sample_storage, sizeof(sample_storage));
    if (s != EFW_OK) return s;
    sampling_set_output(&sampling_ctx, &samples);
    control_set_input(&control_ctx, &samples);

    s = efw_app_add_module(&app, &sampling_module, 10u);
    if (s != EFW_OK) return s;
    s = efw_app_add_module(&app, &control_module, 20u);
    if (s != EFW_OK) return s;
    return efw_app_add_dependency(&app, &control_module, &sampling_module);
}

/* 业务主循环：逐项检查返回值，错误后由应用选择停机/报警。 */
/* app_setup(); efw_app_start(&app); */
/* while (running) efw_app_step(&app); */
/* efw_app_stop(&app); */
```

`board_platform_init` 为 `efw_status_t (*)(void)`：完成板级所需初始化并安装
`efw_platform_ops_t`。Host 可直接传 `efw_platform_host_init`；STM32 可传已有的
平台初始化函数。配置期间也可以注册 HAL、COMM 等底层组件。

## 3. 接口契约

| 接口 | 职责 |
|---|---|
| `efw_app_prepare(app, platform_init)` | 执行 `efw_init()`，调用平台初始化，给 Scheduler 接入平台时钟 |
| `efw_app_add_module(app, module, period_ms)` | 注册模块并配置周期；周期任务保持暂停，不执行业务回调 |
| `efw_app_add_dependency(app, dependent, dependency)` | 两个模块必须已加入同一应用；当场检查环依赖 |
| `efw_app_start(app)` | 初始化模块、冻结配置、启动模块，然后进入 RUNNING |
| `efw_app_step(app)` | 使用平台绝对时间推进一次 Scheduler；不等待、不睡眠、不要求精确每 1 ms 调用 |
| `efw_app_stop(app)` | 停止调度并按逆依赖顺序停止模块；正常运行的应用最终进入 SAFE_STOP |

全部接口返回 `efw_status_t`，只允许任务上下文，复用 App Runtime 的非阻塞执行
guard；递归或并发进入返回 BUSY。配置失败不应被忽略。

### 周期只配置一次

- 普通新模块只写 name、type、ctx、必要回调；不需要另写 `ops.schedule`。
- `period_ms > 0`：创建同名 Scheduler bridge，周期由此参数决定。
- 为复用旧模块，若有 `ops.schedule`，保留其预算、截止时间、故障策略等字段，
  仅以函数参数覆盖周期，不修改原 Module 描述。
- `period_ms == 0`：仅管理生命周期，`step()` 不调用其 poll；此时不接受非空
  `ops.schedule`，避免“零周期但悄悄自动调度”的歧义。
- 添加失败会撤销本次创建的模块，不留下半个模块配置；已成功添加的模块不受影响。
- 不提供热修改周期、运行期添加或移除模块；停止后重新 prepare/组装。

### 启停与错误

状态路径：准备成功 → CONFIGURING → RUNNING → STOPPED。
启动失败进入 FAILED；停止回调失败进入 STOPPING，可再次 stop 重试。

- start 重复调用：已 RUNNING 则成功返回，不重复执行回调。
- start 前所有 bridge 已注册且暂停，因此冻结后启动不需要修改注册表。
- 初始化/启动失败：返回原始错误，尝试 `efw_module_stop_all()` 清理已初始化或
  已启动模块，禁止 step；stop 可再次处理清理失败。不承诺撤销硬件副作用或释放
  用户资源，也不伪装成完全事务。失败后先 stop，再重新 prepare。
- 配置中 stop：不启动模块，已有 bridge 保持暂停；不为停机虚构 RUNNING 转换。
- 运行中 stop：先进入 MAINTENANCE 阻止 tick，再停止模块；全部成功后进入
  SAFE_STOP。stop 失败仍禁止 step，可重试；SAFE_STOP 的平台安全输出动作错误
  按原样返回并保持 STOPPING/应用所有权，下次 stop 重试安全动作，避免把停机
  失败误报为完成。
- stop 成功后可重复 stop；不支持直接 start 重启，重新 prepare 才能开始新一轮。
- 运行期 step 错误沿用 Scheduler 的故障策略，返回错误但不擅自重置整个应用。
- Module 的依赖顺序只约束同轮到期任务，不改变各模块周期。

## 4. 所有权与兼容

- 基于现有全局注册表，同一生命周期 epoch 只允许一个活动函数式应用；另一个
  prepare 返回 BUSY，不能清掉正在运行或尚未清理的应用。
- `efw_app_t` 固定容量，无 malloc；内部只保存已加入模块的指针，用于成员校验。
  不再维护第二套依赖图或调度器。
- Module 描述、名称、context、通信缓冲区仍由用户拥有；Module 描述按原指针
  注册，不复制成另一套对象。停止不是注销，借用对象须保持有效直到下一次
  prepare/`efw_init()` 清空注册表，或通过底层接口完成注销。
- `efw_app_t` 不可复制，字段由框架维护。停止完成前必须保持地址稳定。
- 显式调用旧 `efw_init()`/manifest 初始化会改变 epoch，使旧 app 失效；后续操作
  返回 NOT_READY，不得误操作新注册表。
- 第一版函数式入口要求 `EFW_ENABLE_MODULE=1` 和 `EFW_ENABLE_SCHEDULER=1`。
  关闭功能后旧 API 和裁剪构建不受影响。
- 本入口独占 Module/Scheduler 的组装与执行；使用它后，不要再手动注册模块、
  注册直接任务、tick、poll_all 或切全局生命周期。底层接口仍供独立高级用法使用。
- 现有 `efw_app_manifest_t`、`efw_app_init(manifest)`、生成运行时和所有底层 API
  保持原有签名及行为，不要求旧工程立即迁移。

## 5. 实现位置与验收

在现有 `efw/app/runtime.h`、`src/app/runtime.c` 增加小型函数式入口，复用 Module、
Scheduler、Platform 和现有 App guard。`efw/efw.h` 已聚合 runtime，无需另设框架。

以可运行 Host 示例验证：10 ms 采集 → Mailbox → 20 ms 控制 → 输出 → 停止。
Host 使用可控平台时间，不把 OS 定时误差混入逻辑验收。

完整示例：[`efw/examples/functional_app.c`](../../efw/examples/functional_app.c)。
从仓库根目录运行：

```sh
cmake -S efw -B build/efw-host -DEFW_BUILD_EXAMPLES=ON
cmake --build build/efw-host
./build/efw-host/efw_functional_app_example
ctest --test-dir build/efw-host --output-on-failure
```

示例故意先添加消费者，输出仍为 t=0/20/40/60/80/100 ms，最新采样依次为
1/3/5/7/9/11；最终检查采集 11 次、控制 6 次，以及停止后禁止继续 step。
这只是模拟输出，不代表已验证真实 GPIO、ADC 或板级时序。

测试至少覆盖：

1. 配置不执行业务回调；一个入口启动并自动进入 RUNNING。
2. 周期执行、同轮依赖顺序、停止后不再执行、重复启停。
3. 重复模块、名称冲突、错误参数、环依赖、跨应用成员和容量错误。
4. bridge 注册失败撤销本次 Module，允许修正配置后继续添加。
5. init/start 失败隔离和停止清理；stop 失败可重试。
6. 单应用所有权、epoch 失效、ISR/回调重入保护。
7. 保留旧 manifest 测试；常规、Debug、功能裁剪和聚合编译通过。
