/* lifecycle_fail_demo：init_b 返回失败，验证 configure 回滚与不注册任务。 */

typedef int efw_status_t;

float read_b(void);
efw_status_t init_b(void);
void stop_b(void);
void boot_b_fn(void);

void efw_demo_log_push(int code);

float read_b(void)
{
    return 2.0f;
}

efw_status_t init_b(void)
{
    efw_demo_log_push(3);
    return -1;
}

void boot_b_fn(void)
{
    efw_demo_log_push(4);
}

void stop_b(void)
{
    efw_demo_log_push(8);
}
