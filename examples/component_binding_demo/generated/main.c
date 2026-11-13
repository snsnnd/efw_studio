/* 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。 */
#include <stddef.h>
#include "components.h"
extern float read_temperature(SensorContext* ctx);
extern float scale_temperature(float raw);
extern void write_temperature(float value);

int main(void) {
    SensorContext sensor1_context = {0};
    sensor1_context.scale = 1.0f;
    /* EFW USER BEGIN main_loop */
    for (;;) {
        float sensor1_reading = read_temperature(&sensor1_context);
        float processor1_out = scale_temperature(sensor1_reading);
        write_temperature(processor1_out);
    }
    /* EFW USER END main_loop */
    return 0;
}
