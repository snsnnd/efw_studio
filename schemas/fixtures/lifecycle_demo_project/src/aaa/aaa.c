/* lifecycle_demo 第二个模块：init_after zzz，验证初始化顺序与逆序 stop。 */

float read_b(void);
void init_b(void);
void stop_b(void);
void boot_b_fn(void);

void efw_demo_log_push(int code);

float read_b(void)
{
    return 2.0f;
}

void init_b(void)
{
    efw_demo_log_push(3);
}

void boot_b_fn(void)
{
    efw_demo_log_push(4);
}

void stop_b(void)
{
    efw_demo_log_push(8);
}
