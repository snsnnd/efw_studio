/* branch_demo 的确定性实现：条件在 true/false 间交替，
 * 两个分支记录上一轮 release 的条件值（previous 读取）。 */

typedef _Bool bool;

bool read_flag(void);
void record_true(bool value);
void record_false(bool value);
int efw_demo_flag_calls(void);
int efw_demo_true_count(void);
int efw_demo_false_count(void);
bool efw_demo_last_true(void);
bool efw_demo_last_false(void);

static unsigned flag_calls;
static unsigned true_count;
static unsigned false_count;
static bool last_true;
static bool last_false;

bool read_flag(void)
{
    flag_calls += 1u;
    return (flag_calls % 2u) == 1u;
}

void record_true(bool value)
{
    true_count += 1u;
    last_true = value;
}

void record_false(bool value)
{
    false_count += 1u;
    last_false = value;
}

int efw_demo_flag_calls(void)
{
    return (int)flag_calls;
}

int efw_demo_true_count(void)
{
    return (int)true_count;
}

int efw_demo_false_count(void)
{
    return (int)false_count;
}

bool efw_demo_last_true(void)
{
    return last_true;
}

bool efw_demo_last_false(void)
{
    return last_false;
}
