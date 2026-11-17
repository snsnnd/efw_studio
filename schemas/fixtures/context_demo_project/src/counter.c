typedef struct {
    int count;
} CounterContext;

int bump(CounterContext *context)
{
    context->count += 1;
    return context->count;
}
