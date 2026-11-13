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
