#ifndef APP_H
#define APP_H

#include <stdint.h>

void app_init(void);
void app_tick(void);
float read_light(void);
float process_light(float value);
void write_led(float value);

#endif
