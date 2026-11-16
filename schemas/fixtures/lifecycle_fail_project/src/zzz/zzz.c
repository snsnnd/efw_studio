/* lifecycle_fail_demo：与 lifecycle_demo 相同的记录器与成功模块。 */

float read_a(void);
void init_a(void);
void stop_a(void);
void boot_a_fn(void);

void efw_demo_log_push(int code);
int efw_demo_log_count(void);
int efw_demo_log_at(int index);

static int demo_log[64];
static int demo_log_count;

void efw_demo_log_push(int code)
{
    if (demo_log_count < 64) {
        demo_log[demo_log_count] = code;
        demo_log_count += 1;
    }
}

int efw_demo_log_count(void)
{
    return demo_log_count;
}

int efw_demo_log_at(int index)
{
    return index >= 0 && index < demo_log_count ? demo_log[index] : -1;
}

float read_a(void)
{
    return 1.0f;
}

void init_a(void)
{
    efw_demo_log_push(1);
}

void boot_a_fn(void)
{
    efw_demo_log_push(2);
}

void stop_a(void)
{
    efw_demo_log_push(9);
}
