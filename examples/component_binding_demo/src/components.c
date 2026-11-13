#include "components.h"

float read_temperature(SensorContext *ctx)
{
    float raw = 23.5f;
    ctx->last_value = raw;
    return raw * ctx->scale;
}

float scale_temperature(float raw)
{
    return raw * 1.02f;
}

void write_temperature(float value)
{
    (void)value;
}
