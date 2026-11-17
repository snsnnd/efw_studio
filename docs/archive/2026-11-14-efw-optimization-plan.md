# EFW 性能优化方案

- 日期：2026-11-17
- 范围：`d:\efw_studio\efw`（core / module / scheduler / algorithm / event / LiteTune 等热路径）
- 依据：`docs/archive/2026-11-14-efw-analysis-report.md` 的代码审查与 2026-11-17 MSVC 实测（默认配置 40/40 测试通过）
- 原则：**先测量，再优化；先降复杂度，再抠指令；不牺牲生命周期、handle/epoch 与并发安全**
- 状态：方案文档，未修改任何源码

---

## 1. 结论摘要

EFW 不是“没有优化”，而是把**安全性、确定性和可测试性**放在了绝对性能之前。数据结构层面已经有不少 O(1) 设计；真正值得动的是少数**重复计算、线性查找和重型数学**。

| 优先级 | 优化项 | 位置 | 现状 | 目标 |
|---|---|---|---|---|
| P0 | `efw_module_poll_all()` 每次重建拓扑序 | `src/module/module_registry.c:978-1011` | 每次 poll 都 `O(n²×E)` 量级 | 配置/冻结期算一次，poll 直接复用 |
| P1 | 算法 `run` 每次线性查 guard 下标 | `src/algorithm/algorithm_registry.c:37-64` | 每次 run 多一次 O(n) 扫描 | handle 解析时直接得到 index，O(1) |
| P1 | Scheduler 统计/预算的 64 位运算 | `src/core/scheduler.c:77-86,703-732` | 每任务每 tick 可能有 64 位乘除 | 注册期预计算，运行期尽量 32 位 |
| P1 | 姿态互补滤波的 double `atan2/sqrt` | `src/algorithm/estimator/attitude_complementary.c:78-80,118-122` | M4F 上 double 数学为软件实现 | 改 `float` 或定点/近似，按需开启 |
| P2 | Module Scheduler bridge 每次查 index | `src/module/module_registry.c:197-207,424-430` | 每周期 O(n) | 注册时缓存，O(1) |
| P2 | LiteTune RX 逐字节临界区 | `include/efw/debug/litetune/include/lt_rx.h:63-94,227-263` | 每字节 enter/exit | 真 SPSC 无锁环或批量搬运 |
| P2 | Event queue 逐条临界区 + 固定复制 | `src/core/event.c:172-212,246-262` | 每条消息一次临界区 | 高频流改用 SPSC，或批量/减小复制 |
| 不做 | 注册表名称查找、handle 校验、PID/滑动平均 | — | 配置期或已 O(1) | 保持现状，避免负优化 |

一句话：**最大的算法收益来自 `poll_all` 的拓扑序缓存；最大的常数收益来自算法 guard 下标和 Scheduler 64 位数学；姿态解算和 LiteTune 是否优化取决于实际使用频率。**

---

## 2. 优化原则

1. **先测量，后动手**  
   用 Scheduler 的 `last_runtime_us` / `max_runtime_us`、cycle counter、DWT 或宿主 benchmark 找到真正的热点。没有数据支持的“优化”很容易变成负优化。

2. **先降复杂度，再抠指令**  
   O(n²) → O(n) 的收益通常远大于把一次比较从 5 个周期降到 3 个周期。

3. **保持 API 与语义不变**  
   优化不能改变：
   - handle/epoch 失效规则；
   - 生命周期门禁与错误码；
   - SAFE_STOP / fault policy 行为；
   - 静态分配、无 malloc；
   - ISR/任务的并发契约。

4. **配置期可以慢，运行期必须稳**  
   名称查找、依赖图、注册、拓扑排序都属于配置期；运行期只应做 handle 解析、回调和必要统计。

5. **不为调试路径优化控制环**  
   `snprintf/sscanf`、LiteTune 组帧、日志格式化都在调试路径；控制环要快，就编译掉 debug，而不是把调试代码改快。

6. **安全机制不优化掉**  
   handle tag/generation/epoch 校验、执行 guard、生命周期检查是框架的价值所在；不要为了省几个比较删掉。

---

## 3. 已经做对的部分（不要重复优化）

| 模块 | 现状 | 结论 |
|---|---|---|
| 固定块内存池 `pool.h` | O(1) alloc/free，空闲链表内嵌块头 | 保持 |
| 滑动平均 `moving_average.c` | O(1) 增量 sum | 保持 |
| PID / 低通 / 斜坡 | 常数时间，无循环 | 保持 |
| handle 解析 `handle.h` | 索引 O(1)，tag/generation/epoch 校验 | 保持 |
| SPSC channel `channel.c` | C11 acquire/release 无锁环 | 保持，可作为 LiteTune RX 的参考 |
| Scheduler 主循环 | 单次遍历任务表，O(任务数) | 保持 |
| 注册表名称查找 | 仅配置期/绑定查询使用 | 不要移回运行期 |
| 依赖图 | 仅配置期建图/查环 | 不要做成运行期图查询 |
| 静态分配 | 无 malloc，容量编译期确定 | 保持 |

---

## 4. 热点分析与方案

### 4.1 P0：`efw_module_poll_all()` 每次重建拓扑序

**现状**

`src/module/module_registry.c:978-1011`：

```c
efw_status_t efw_module_poll_all(void) {
    ...
    lifecycle_status = module_build_execution_order();   // 每次 poll 都重建
    if (lifecycle_status != EFW_OK) ...
    for (order_index = 0; order_index < g_module_order_n; ++order_index) {
        ...
    }
}
```

`module_build_execution_order()`（`:217-249`）的逻辑：

- `while (g_module_order_n < g_module_n)`；
- 每轮扫描最多 `n` 个候选；
- 每个候选再扫描 `n` 个依赖；
- 每个依赖判断调用 `module_has_dependency()` → `efw_dependency_has_edge()`（`src/core/dependency.c:167-186`），线性扫描最多 `E` 条边。

**为什么是热点**

这是纯库模式（不用 Scheduler）下的主循环入口。模块数 `n`、依赖边 `E` 越大，每次 poll 的重复计算越明显。粗略最坏量级是 `O(n² × E)`，n=32、E=64 时可达到 10⁵~10⁶ 次边比较/次 poll（实际依赖稀疏会小很多，但仍是纯重复计算）。

拓扑序只在以下时刻变化：

- 注册/注销模块；
- 增加/删除模块依赖；
- 初始化/重置模块表。

这些操作都发生在 CONFIGURING（`efw_module_add_dependency` 还要求模块处于 REGISTERED），**运行期不会变**。

**方案**

在模块注册表里维护：

```c
static bool g_module_order_dirty = true;

static efw_status_t module_ensure_order(void)
{
    if (!g_module_order_dirty) return EFW_OK;
    efw_status_t s = module_build_execution_order();
    if (s == EFW_OK) g_module_order_dirty = false;
    return s;
}
```

- `insert_module_sorted()` / `efw_module_unregister()` / `efw_module_add_dependency()` / `efw_module_remove_dependency()` / `efw_module_registry_init*()` 里把 `g_module_order_dirty = true`；
- `poll_all` / `init_all` / `start_all` / `stop_all` 改为调用 `module_ensure_order()`；
- 或者在 `efw_app_start()` 进入 FROZEN 前显式构建一次，之后只读。

**预期收益**

- `poll_all` 从“每次重建”变成“首次构建、后续 O(n) 遍历”；
- 模块数越多、依赖越多，收益越明显；
- 对 Scheduler 模式无影响（Scheduler 本来就使用预计算顺序）。

**风险**

- 忘记在某个写操作后置 dirty → 顺序过期。  
  缓解：把所有修改 `g_modules` / 依赖边的路径集中到少数函数，并在这些函数里置 dirty；用 `efw_module_workflow_order` 测试覆盖。
- 运行期不允许改模块表，所以缓存是安全的；如果未来允许运行期注册，需要重新评估。

**验收**

- `efw_module_workflow_order`、`efw_module_workflow_schedule`、`efw_functional_app_*` 全过；
- 增加一个 benchmark：n=16/32 模块、E=16/64 边，比较优化前后 `poll_all` 耗时；
- 确认 `poll_all` 在 CONFIGURING 首次调用、依赖变化后、新 epoch 后都能得到正确顺序。

---

### 4.2 P1：算法 `run` 每次线性查 guard 下标

**现状**

`src/algorithm/algorithm_registry.c:37-44`：

```c
static size_t algorithm_index_of(const efw_algo_ops_t *ops) {
    size_t count = efw_registry_count(&g_algo_registry);
    for (size_t i = 0u; i < count; ++i) {
        if (efw_registry_at(&g_algo_registry, i) == (const void *)ops) return i;
    }
    return count;
}
```

`algorithm_run_ops()`（`:46-64`）：

```c
index = algorithm_index_of(ops);                    // 每次 run 一次 O(n)
status = efw_execution_guard_try_acquire(&g_algo_execution_guards[index], ops);
```

`efw_algo_run_handle()` 已经通过 handle 解析到 ops，但仍要多做一次线性扫描。

**为什么是热点**

控制环里 PID、滤波、估计器通常每周期调用一次。n≤16 时单次不贵，但 1kHz~10kHz 下是固定开销；而且这是“已经有 handle 却还要查表”的重复工作。

**方案（推荐 A）**

A. **让 handle 解析同时返回 registry 下标**

在 `internal/handle.h` 增加一个内部辅助：

```c
static inline efw_status_t efw_handle_registry_resolve_index(
    const efw_handle_registry_t *registry,
    efw_handle_t handle,
    const void **out_object,
    size_t *out_index);
```

`efw_registry_get_by_handle` 增加一个内部变体，返回 ops + index。  
`efw_algo_run_handle()` / `efw_algo_reset_handle()` 直接使用 index，不再调用 `algorithm_index_of()`。

B. **在 handle 槽位中存 registry 下标**  
修改 handle slot 结构，增加 `uint16_t registry_index`；注册/删除时维护。这样任何层都能 O(1) 拿到下标，但会改动核心结构，影响面更大。

C. **ops → index 哈希表**  
配置期构建，运行期 O(1)；但删除/填洞后要更新，复杂度和内存都更高，不推荐。

**预期收益**

- 每次 `run` 少一次 O(n) 扫描；
- 对 n=16、10kHz 的控制环，约减少 16 万次比较/秒（量级估算，需实测）；
- 与 handle 语义完全兼容。

**风险**

- 删除算法时 registry 会“末尾填洞”，index 会变化；`efw_algo_unregister()` 已经在删除后重新绑定 guard（`:188-193`），需要确保新的 resolve 返回的是删除后的当前 index。
- 不要在公开 API 暴露 index，避免用户缓存。

**验收**

- `efw_algorithm_contract_test`、`efw_device_contract_test`、line follower 测试全过；
- 增加一个 benchmark：`efw_algo_run_handle` 在 1/8/16 个算法下的耗时；
- 并发 run/unregister 行为保持不变（仍是已记录的 TOCTOU 限制，不在本次优化范围）。

---

### 4.3 P1：Scheduler 统计/预算的 64 位运算

**现状**

`src/core/scheduler.c:77-86`：

```c
static uint32_t cycles_to_microseconds(uint32_t cycles, uint32_t frequency_hz) {
    uint64_t scaled = (uint64_t)cycles * 1000000u;
    uint64_t microseconds = (scaled + frequency_hz - 1u) / frequency_hz;
    return microseconds > UINT32_MAX ? UINT32_MAX : (uint32_t)microseconds;
}
```

`src/core/scheduler.c:720-732`：

```c
uint64_t budget_us = ...;
bool budget_overrun = (uint64_t)slot->last_runtime_us > budget_us;

uint64_t deadline_us = ...;
uint64_t elapsed_to_completion_us =
    (uint64_t)slot->last_start_lateness_ms * 1000u + slot->last_runtime_us;
bool deadline_missed = elapsed_to_completion_us > deadline_us;
```

**为什么是热点**

- `cycles_to_microseconds()` 每任务每 tick 调用（如果启用了 cycle counter）；
- `budget_us` / `deadline_us` 每任务每 tick 做 64 位乘加；
- Cortex-M3/M4 没有 64 位硬件乘除，64 位除法是库函数，开销可达数百周期。

**方案**

1. **注册期预计算**
   - 注册任务时计算并缓存：
     - `effective_budget_us`（默认 `period_ms*1000`）；
     - `effective_deadline_us`（默认 `deadline_ms*1000`）；
   - 之后 tick 只读取缓存，不再每 tick 做 `period_ms*1000`。

2. **运行期尽量 32 位**
   - `last_runtime_us`、`last_start_lateness_ms` 都是 32 位；
   - 用饱和加法计算 `elapsed_to_completion_us`：
     ```c
     uint32_t lateness_us = saturating_mul_u32(lateness_ms, 1000u);
     uint32_t elapsed_us = saturating_add_u32(lateness_us, runtime_us);
     ```
   - `budget_us` / `deadline_us` 超过 `UINT32_MAX` 时饱和到 `UINT32_MAX`；比较仍在 32 位完成。
   - `cycles_to_microseconds()`：
     - 预计算 `cycles_per_us` 或使用移位（如果频率是 2 的幂）；
     - 对常见频率（1MHz、72MHz、168MHz）可在注册期算好缩放因子；
     - 或者只在调试/统计模式下做周期采样，正常运行时关闭 cycle counter。

3. **统计分级**
   - 增加编译期开关，例如 `EFW_SCHEDULER_DETAILED_STATS`：
     - 关闭时只保留 `run_count` / `missed_releases` / `overrun_count` 等计数，不做微秒换算；
     - 打开时保留 WCET/cycle 统计。
   - 这样量产固件不背统计的 64 位开销。

**预期收益**

- 每任务每 tick 减少 1~2 次 64 位除法/乘法；
- 16 任务、1kHz 下约减少 1.6 万次 64 位计算/秒；在 M3/M4 上可能是几个百分点的 CPU（需实测）；
- 统计数据仍然正确，边界用饱和处理。

**风险**

- 32 位饱和会改变极端值的语义（例如超过 49 天的 lateness）；需要在文档中写明“饱和”而不是“回绕”。
- 任何优化都必须保留 uint32 时间回绕语义；用饱和加法时注意不要引入新的回绕错误。

**验收**

- `efw_smoke_test`、`efw_scheduler_long_soak_test`、`efw_fault_policy_test` 全过；
- 增加边界测试：`period_ms=INT32_MAX`、`budget_us=UINT32_MAX`、`lateness` 接近 `UINT32_MAX`；
- 对比优化前后的 tick WCET（cycle counter 或 DWT）。

---

### 4.4 P1：姿态互补滤波的 double 数学

**现状**

`src/algorithm/estimator/attitude_complementary.c:78-80`：

```c
extern double atan2(double, double);
extern double sqrt(double);
```

`:118-122`：

```c
accel_roll = (float)(atan2((double)input->ay, (double)input->az) * EFW_RAD_TO_DEG);
accel_pitch = (float)(atan2((double)-input->ax,
                   sqrt((double)input->ay * (double)input->ay +
                        (double)input->az * (double)input->az))
                   * EFW_RAD_TO_DEG);
```

**为什么是热点**

- Cortex-M4F 只有单精度 FPU，`double` 数学通常走软件库；
- `atan2` + `sqrt` 每周期两次，是明显的重型数学；
- 如果 IMU 更新率 1kHz，这会成为控制环的大头。

**方案**

1. **默认使用 float 版本**
   - `atan2f()` / `sqrtf()`；
   - 精度对互补滤波足够（姿态角通常不需要 double）。
   - 可用编译期开关 `EFW_ALGO_ATTITUDE_USE_FLOAT` 默认 1；保留 double 作为兼容选项。

2. **进一步：定点/近似**
   - `atan2` 可用 CORDIC 或查表 + 线性插值；
   - `sqrt` 可用 `sqrtf` 或快速平方根倒数（精度需验证）；
   - 只在极端资源受限或超高频场景使用，避免过度复杂化。

3. **按需编译**
   - README 已经说明该算法会拉入浮点数学库，单项约 5.8KB；继续保持“不用就不开”。

**预期收益**

- M4F 上 `atan2f/sqrtf` 通常比 double 版快数倍；
- 控制环频率越高，收益越明显；
- 精度损失可通过测试量化。

**风险**

- 角度精度/噪声特性变化；需要与 double 版做数值对比（例如静态/动态输入，误差 < 0.1° 或按项目要求）。
- 不要改变互补滤波的 alpha/dt 语义。

**验收**

- 新增数值测试：给定一组 ax/ay/az/gx/gy/dt，比较 float 与 double 输出的误差；
- `efw_algorithm_contract_test` 全过；
- 实测 M4F 上单次 run 的周期数（可用 DWT）。

---

### 4.5 P2：Module Scheduler bridge 每次查 index

**现状**

`src/module/module_registry.c:197-207`：

```c
static efw_status_t module_index_for_ops(const efw_module_ops_t *ops, size_t *out_index) {
    for (size_t i = 0; i < g_module_n; ++i) {
        if (g_modules[i] == ops) { *out_index = i; return EFW_OK; }
    }
    return EFW_ERR_NOT_FOUND;
}
```

`module_scheduler_poll()`（`:424-430`）每周期调用：

```c
size_t index;
efw_status_t s = module_index_for_ops(ops, &index);
return s == EFW_OK ? module_poll_at(index, true, false) : s;
```

**为什么是热点**

Scheduler bridge 每个周期都会执行；n=32 时是 O(n) 扫描。它不像名称查找只发生在配置期。

**方案**

- 注册 bridge 时缓存 module index；
- 由于 `insert_module_sorted()` 会移动数组，缓存需要在这两处更新：
  - 新模块插入（后续模块 index +1）；
  - 模块注销（后续模块 index -1）。
- 更稳的做法：让 bridge 的 `ctx` 指向一个**稳定的 per-module 记录**，记录里存 ops 指针和当前 index；模块表移动时只更新记录，不更新 scheduler 任务。
- 或者给 scheduler task slot 增加一个 `uint16_t user_index`，由 Module 层维护；不改公开 API。

**预期收益**

- 每周期少一次 O(n) 扫描；
- n=32、16 个 bridge、1kHz 下约减少 51 万次比较/秒（量级估算）。

**风险**

- index 缓存与模块数组移动不同步 → 跑错模块或越界；
- 必须用 `efw_module_workflow_order`、`efw_module_state_handle_test`、`efw_app_execution_test` 覆盖插入/注销/重排。

**验收**

- 模块插入、注销、依赖重排后，bridge 仍指向正确模块；
- 性能 benchmark 显示 `module_scheduler_poll` 的固定开销下降。

---

### 4.6 P2：LiteTune RX 逐字节临界区

**现状**

`include/efw/debug/litetune/include/lt_rx.h:63-94`：

```c
static uint8_t lt_rx_ring_push_(uint8_t byte) {
    LT_CRITICAL_ENTER();
    ...
    LT_CRITICAL_EXIT();
}
static uint8_t lt_rx_ring_pop_(uint8_t *byte) {
    LT_CRITICAL_ENTER();
    ...
    LT_CRITICAL_EXIT();
}
```

`:227-263` 的 ISR 入口逐字节调用 push；process 逐字节 pop。

**为什么是热点**

- 每个字节 1~2 次临界区 enter/exit；
- 115200 波特率约 11.5KB/s，若每字节中断/处理，临界区开销显著；
- 调试通道通常不是控制环，但如果用它传高频遥测，就会成为瓶颈。

**方案**

1. **真 SPSC 环**  
   参考 `src/core/channel.c`：
   - ISR 只写 `head`（release）；
   - process 只写 `tail`（release）；
   - 读写用 acquire/release，不需要临界区；
   - 环形容量和 `uint16_t` 索引的回绕要处理。

2. **批量搬运**
   - ISR 不逐字节处理，而是把 DMA/IDLE 缓冲区整段推入环形；
   - process 一次弹出多字节，再在本地做 COBS 分帧；
   - 这样临界区从“每字节”降到“每批”。

3. **保留 LT_CRITICAL 只保护状态机**  
   临界区只用于 `lt_state_*`、待处理标志等短小状态，不用于逐字节数据搬运。

**预期收益**

- 大幅降低 RX 中断/处理开销；
- 高波特率/高频遥测下更明显。

**风险**

- ISR/任务内存序；必须用 C11 atomics 或平台 barrier，不能靠普通变量；
- 溢出、丢弃、半帧处理要重新设计并做压力测试；
- 属于协议层改动，风险高于前几项，建议最后做。

**验收**

- 新增 COBS/RX 压力测试：随机字节流、超长帧、恰好整帧、断帧、溢出；
- 与主机端 LiteTune 做长时间双向通信；
- 在 ISR 高频率注入下无丢帧/错帧（或按设计丢弃并计数）。

---

### 4.7 P2：Event queue 的临界区与复制

**现状**

`src/core/event.c:172-212` 每条消息 post：

- 进入平台临界区；
- 复制 `event_name`、`data`（固定 `EFW_EVENT_ITEM_MAX_SIZE`）；
- 更新 tail/count/统计；
- 退出临界区。

`:246-262` 每条 pop 同样进出临界区。

**为什么是热点**

- 高频事件流（例如每 1ms 多条）下，临界区会成为瓶颈；
- 单条消息固定 68 字节（默认 name 32 + data 32 + 头），复制成本不低；
- 它是 MPSC（多生产者、单消费者），不是纯 SPSC。

**方案**

1. **高频小数据改用 SPSC channel**  
   如果只有一个生产者，直接用 `efw_spsc_channel_*`，无锁、无临界区。

2. **多生产者场景**
   - 保持临界区，但减少复制：小消息只存 topic_id + 固定小 payload；
   - 或者每个生产者一个 SPSC 环，消费者轮询多个环（MPSC 的常见替代）；
   - 或者批量 post/process，把“每条一次临界区”变成“每批一次”。

3. **不要为了省复制而存指针**
   - 事件队列的语义是“入队即复制、调用方可立即复用缓冲区”；
   - 改成指针会引入生命周期问题，除非明确改成“调用方保证生命周期”的新 API。

**预期收益**

- 高频事件流下降低临界区次数和复制量；
- 低频控制事件保持现状即可。

**风险**

- MPSC 无锁实现复杂；不要为了性能引入难验证的算法；
- 事件顺序、丢弃计数、ISR 安全语义必须保持。

**验收**

- `efw_event_long_soak_test`、`efw_host_concurrency_test`、`efw_fuzz_test` 全过；
- 增加多生产者压力测试（ISR + 任务同时 post）。

---

### 4.8 P3 / 低优先级

| 项 | 位置 | 说明 |
|---|---|---|
| `efw_module_poll_handle()` 的 O(n) index 查找 | `src/module/module_registry.c:910-932` | 运行期应优先用 Scheduler 或批量 poll；如果频繁单模块 poll，可复用 4.2 的 index 解析 |
| `efw_scheduler_take_release_pending()` 每任务一次临界区 | `src/core/scheduler.c:138-148` | 可改为原子 pending 标志或批量检查；先测量 |
| `scheduler_emit_trace` 的 `snprintf` | `src/debug/efw_debug.c:326-344` | 仅在 debug trace 开启时；控制环应关闭 trace |
| `efw_debug` 的 `snprintf/sscanf` | `src/debug/efw_debug.c`、`efw_debug_litetune_trace.inc` | 调试路径，不建议优化；应支持编译裁剪 |
| `efw_command` 的 `strlen/strcmp` | `src/core/command.c` | 控制台路径，不在控制环 |
| `efw_event_queue` 固定 68B 复制 | `src/core/event.c` | 低频事件可接受；高频改用 channel |
| `efw_dependency_add` 的环检测 | `src/core/dependency.c:64-107` | 配置期，不建议优化 |

---

## 5. 不建议优化的地方

1. **注册表名称查找**  
   `efw_registry_find()` 是线性 `strcmp`，但只用于配置期和绑定查询；运行期用 handle。把它改成哈希表会增加 RAM 和复杂度，收益只在配置期。

2. **handle tag/generation/epoch 校验**  
   这是防止跨注册表误用和旧 handle 的核心机制。不要为了省几个比较删掉。

3. **依赖图**  
   配置期建图、查环；运行期不查。不要把它做成运行期图查询或动态拓扑。

4. **PID / 滑动平均 / 低通**  
   已经是 O(1)、常数时间；没有明显优化空间，改复杂了反而难验证。

5. **静态分配 / 固定容量**  
   不要为了“更灵活”引入 malloc 或动态扩容；这会把确定性优势丢掉。

6. **Debug/LiteTune 的格式化**  
   它们不在控制环。需要性能就编译掉 debug，而不是把 `snprintf` 改快。

---

## 6. 测量方法与基线

### 6.1 运行期测量

- **Scheduler 内置统计**：
  - `last_runtime_us` / `max_runtime_us`；
  - `last_runtime_cycles` / `max_runtime_cycles`；
  - `last_start_lateness_ms` / `max_start_lateness_ms`；
  - `overrun_count` / `deadline_miss_count`。
- **Cycle counter / DWT**：
  - 在 platform 提供 `cycle_counter`；
  - 对 `poll_all`、`algo_run`、`sensor_read`、`actuator_write` 做微基准。
- **GPIO 翻转 + 示波器**：
  - 测 ISR 延迟、任务 WCET、临界区长度。

### 6.2 宿主 benchmark

建议新增一个**不放进默认 ctest**的 benchmark 目标（避免拖慢 CI）：

- `poll_all`：n=8/16/32 模块，E=0/16/64 边；
- `efw_algo_run_handle`：1/8/16 个算法；
- `module_scheduler_poll`：1/8/16 个 bridge；
- `efw_lock`/event post：单生产者/多生产者；
- LiteTune RX：随机字节流、整帧、断帧。

输出：每次调用的平均/最大周期数，以及优化前后对比。

### 6.3 构建矩阵

每次优化后至少跑：

- 默认全功能（当前 MSVC 需要 `/utf-8 /experimental:c11atomics`）；
- `EFW_ENABLE_COMM=0`（修 H1 后）；
- `EFW_ENABLE_DEBUG_BUILD=ON`（修 H2 后）；
- GCC/Clang（当前机器没有，需要 CI）；
- 量产精简 / 最小配置。

---

## 7. 实施路线

### Phase 0：基线（1~2 天）

- 建立 benchmark 目标与基线数据；
- 记录默认配置的 `poll_all`、`algo_run`、tick WCET；
- 确认 ctest 40/40 通过。

### Phase 1：低风险、高收益（2~3 天）

1. **4.1 `poll_all` 拓扑序缓存**（P0）；
2. **4.2 算法 guard 下标 O(1)**（P1）；
3. 跑完整测试 + benchmark 对比。

### Phase 2：中等风险（3~5 天）

4. **4.3 Scheduler 预计算/32 位数学**；
5. **4.4 姿态 float 数学**；
6. **4.5 Module bridge index 缓存**；
7. 边界测试 + 实测 WCET。

### Phase 3：协议/并发优化（1~2 周）

8. **4.6 LiteTune RX 无锁/批量**；
9. **4.7 Event queue 高频路径**；
10. 压力测试、fuzz、长时间双向通信。

> 注意：Phase 3 的风险明显高于前两阶段。如果 LiteTune 只是调试通道，优先级可以降到最低；先把 Phase 1/2 做完，通常已经能覆盖大多数控制环性能需求。

---

## 8. 验收清单

每项优化都必须满足：

- [ ] `ctest` 全部通过（当前基线 40/40）；
- [ ] `efw_scheduler_long_soak_test`、`efw_event_long_soak_test`、`efw_host_concurrency_test`、`efw_fuzz_test` 通过；
- [ ] 相关契约测试通过（registry / module_state_handle / device_contract / algorithm_contract）；
- [ ] 不改变公开 API 语义与错误码；
- [ ] 不引入动态内存；
- [ ] Flash/RAM 不增加（最好下降）；
- [ ] benchmark 有可量化提升（记录优化前后数据）；
- [ ] ISR 延迟、临界区长度没有变差；
- [ ] 裁剪配置（COMM=0、DEBUG=ON）仍可构建（修完 H1/H2 后）。

---

## 9. 风险与回滚

| 优化 | 主要风险 | 回滚方式 |
|---|---|---|
| 拓扑序缓存 | dirty 标志漏置，顺序过期 | 保留 `module_build_execution_order()` 作为 fallback；出问题可回到每次重建 |
| 算法 index 缓存 | registry 填洞后 index 过期 | 保留 `algorithm_index_of()` 旧路径，按宏切换 |
| Scheduler 32 位数学 | 饱和/回绕语义变化 | 保留 64 位实现，加编译期开关 |
| 姿态 float | 精度下降 | 保留 double 版本，`EFW_ALGO_ATTITUDE_USE_FLOAT` 可切回 |
| Module bridge index | 模块数组移动后错位 | 使用稳定 per-module 记录，或回退到 O(n) 查找 |
| LiteTune RX 无锁 | 内存序/丢帧 | 保留临界区版本，按宏切换 |
| Event queue 批量化 | 顺序/丢弃语义变化 | 保留旧队列实现，按宏切换 |

建议所有优化都用**编译期开关 + 旧实现保留**的方式落地，至少保留一个版本周期，方便回滚和 A/B 对比。

---

## 10. 附录：关键文件索引

- `src/module/module_registry.c:217-249`：拓扑序构建；
- `src/module/module_registry.c:978-1011`：`efw_module_poll_all`；
- `src/module/module_registry.c:197-207`：`module_index_for_ops`；
- `src/module/module_registry.c:424-430`：Scheduler bridge；
- `src/algorithm/algorithm_registry.c:37-64`：算法 index/guard；
- `src/core/scheduler.c:77-86,703-732`：cycle/预算/截止期；
- `src/algorithm/estimator/attitude_complementary.c:78-80,118-122`：double math；
- `include/efw/debug/litetune/include/lt_rx.h:63-94,227-263`：RX ring；
- `src/core/event.c:172-212,246-262`：事件队列；
- `src/core/channel.c`：SPSC 参考实现；
- `src/internal/pool.h`：O(1) 内存池参考；
- `src/algorithm/filter/moving_average.c`：O(1) 增量算法参考。

---

## 11. 最后一句

**EFW 的性能优化不应是“把框架改快”，而应是“把重复计算和重型数学从运行期拿掉”。**  
先做 4.1 和 4.2，通常就能拿到最大的确定性收益；4.3/4.4 取决于你是否启用了 cycle counter 和姿态解算；4.6/4.7 只有在 LiteTune/事件流真的成为瓶颈时才值得投入。
