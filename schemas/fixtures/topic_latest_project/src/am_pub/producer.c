/* topic_latest_demo 生产者：每次 release 返回递增的 f32。 */

float next_value(void);
int efw_demo_publish_count(void);

static unsigned publish_count;

float next_value(void)
{
    publish_count += 1u;
    return (float)publish_count;
}

int efw_demo_publish_count(void)
{
    return (int)publish_count;
}
