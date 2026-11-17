/* record 载荷直传：生产 record，经 latest topic，订阅端写入 record 槽位。
 * 刻意不包含头文件，保证 pycparser 能给出 verified 签名。 */

typedef struct {
    int value;
} Sample;

Sample read_sample(void);

Sample read_sample(void)
{
    Sample sample;
    sample.value = 42;
    return sample;
}
