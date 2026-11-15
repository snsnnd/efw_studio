/* sensor_demo 的确定性实现：read_sensor 恒返回 3.5，write_value 记录调用。
 * 刻意不包含任何头文件与条件编译，保证 pycparser 能给出 verified 签名。 */

float read_sensor(void);
void write_value(float value);
int efw_demo_read_count(void);
int efw_demo_write_count(void);
float efw_demo_last_value(void);

static unsigned demo_read_count;
static unsigned demo_write_count;
static float demo_last_value;

float read_sensor(void)
{
    demo_read_count += 1u;
    return 3.5f;
}

void write_value(float value)
{
    demo_write_count += 1u;
    demo_last_value = value;
}

int efw_demo_read_count(void)
{
    return (int)demo_read_count;
}

int efw_demo_write_count(void)
{
    return (int)demo_write_count;
}

float efw_demo_last_value(void)
{
    return demo_last_value;
}
