/* algorithm_demo：给 PID 与滑动平均提供确定性输入，并记录最终输出。 */
float read_setpoint(void);
float read_feedback(void);
void write_output(float value);
float efw_demo_last_output(void);

static float demo_last_output;

float read_setpoint(void)
{
    return 2.0f;
}

float read_feedback(void)
{
    return 1.5f;
}

void write_output(float value)
{
    demo_last_output = value;
}

float efw_demo_last_output(void)
{
    return demo_last_output;
}
