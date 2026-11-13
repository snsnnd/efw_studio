#ifndef COMPONENTS_H
#define COMPONENTS_H

typedef struct SensorContext {
    float scale;
    float last_value;
} SensorContext;

float read_temperature(SensorContext *ctx);
float scale_temperature(float raw);
void write_temperature(float value);

#endif
