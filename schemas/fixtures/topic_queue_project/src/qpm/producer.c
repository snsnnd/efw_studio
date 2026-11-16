/* topic_queue_demo 生产者：每次 release 返回递增的 f32。 */

float next_value(void);

static unsigned publish_count;

float next_value(void)
{
    publish_count += 1u;
    return (float)publish_count;
}
