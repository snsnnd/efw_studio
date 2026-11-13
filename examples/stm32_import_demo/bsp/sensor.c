#include "main.h"

/* @efw.function type=sensor.custom label="读取温度" */
float read_temperature(SensorContext *ctx)
{
    ctx->last_value = 23.5f;
    return ctx->last_value * ctx->scale;
}
