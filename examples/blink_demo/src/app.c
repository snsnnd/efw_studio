#include "app.h"
#include "../board/gpio.h"

static uint32_t tick_count;

/* EFW USER BEGIN on_tick */
void app_tick(void) {
    tick_count++;
    if (tick_count % 500u == 0u) {
        gpio_led_toggle();
    }
}
/* EFW USER END on_tick */

void app_init(void) {
    tick_count = 0;
    gpio_led_init();
}

/* 迁移样本使用的显式绑定函数：读取、处理、输出各一个。 */
float read_light(void) {
    return (float)(tick_count % 2u);
}

float process_light(float value) {
    return value;
}

void write_led(float value) {
    if (value != 0.0f) {
        gpio_led_toggle();
    }
}
