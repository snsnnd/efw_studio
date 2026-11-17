/* record 转换钩子：publish 前从共享上下文填充消息，poll 后写回上下文。
 * 刻意不包含头文件，保证 pycparser 能给出 verified 签名。 */

typedef struct {
    int value;
} Sample;

typedef struct {
    int base;
} Ctx;

Ctx *Ctx_Global(void);
void Sample_FromContext(Sample *message, const Ctx *context);
void Sample_ToContext(const Sample *message, Ctx *context);
void Ctx_SetBase(int value);
int Ctx_Base(void);

static Ctx g_ctx;

Ctx *Ctx_Global(void)
{
    return &g_ctx;
}

void Sample_FromContext(Sample *message, const Ctx *context)
{
    message->value = context->base + 1;
}

void Sample_ToContext(const Sample *message, Ctx *context)
{
    context->base = message->value;
}

void Ctx_SetBase(int value)
{
    g_ctx.base = value;
}

int Ctx_Base(void)
{
    return g_ctx.base;
}
