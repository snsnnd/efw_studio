/* topic_queue_demo 消费者：按 FIFO 记录队列值。 */

void record_value(float value);
int efw_demo_record_count(void);
float efw_demo_last_value(void);

static unsigned record_count;
static float last_value;

void record_value(float value)
{
    record_count += 1u;
    last_value = value;
}

int efw_demo_record_count(void)
{
    return (int)record_count;
}

float efw_demo_last_value(void)
{
    return last_value;
}
