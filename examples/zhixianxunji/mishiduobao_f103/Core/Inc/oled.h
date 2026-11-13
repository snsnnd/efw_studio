#ifndef OLED_H
#define OLED_H

#include "main.h"

uint8_t OLED_Init(void);
uint8_t OLED_IsAvailable(void);
void OLED_Clear(void);
void OLED_DrawText6x8(uint8_t x, uint8_t y, const char *text);
void OLED_DrawGlyph16(uint8_t x, uint8_t y, const uint8_t *glyph);
void OLED_Update(void);
void OLED_Service(void);

#endif
