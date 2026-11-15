#include "components.h"

/* @efw.function type=sensor.custom */
float read_temperature(SensorContext *ctx)
{
    float raw = 23.5f;
    ctx->last_value = raw;
    return raw * ctx->scale;
}

/* @efw.function type=processor.custom */
float scale_temperature(float raw)
{
    return raw * 1.02f;
}

/* @efw.function type=actuator.custom */
void write_temperature(float value)
{
    (void)value;
}
