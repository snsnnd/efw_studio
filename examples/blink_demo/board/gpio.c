#include "gpio.h"
#include <stdint.h>

/* 板级 LED：ATmega328P PB5（Arduino Uno 板载 LED）。 */

/* EFW USER BEGIN led_port */
static volatile uint8_t *led_ddr = (volatile uint8_t *)0x24;
static volatile uint8_t *led_port = (volatile uint8_t *)0x25;
static uint8_t led_mask = (uint8_t)(1u << 5);
/* EFW USER END led_port */

void gpio_led_init(void) {
    *led_ddr |= led_mask;
}

void gpio_led_toggle(void) {
    *led_port ^= led_mask;
}
