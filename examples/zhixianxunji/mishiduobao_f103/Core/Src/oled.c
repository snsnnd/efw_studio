#include "oled.h"
#include "i2c.h"
#include "app_config.h"
#include <string.h>

#define OLED_WIDTH   128U
#define OLED_HEIGHT   64U
#define OLED_PAGES     8U
#define OLED_CHUNK_SIZE 16U
#define OLED_ADDRESS  (OLED_I2C_ADDRESS_7BIT << 1)

static uint8_t oled_buffer[OLED_WIDTH * OLED_PAGES];
static uint8_t oled_available;
static uint8_t oled_refresh_pending;
static uint8_t oled_page;
static uint8_t oled_column;

static const uint8_t font_digits[10][5] = {
  {0x3E,0x51,0x49,0x45,0x3E}, {0x00,0x42,0x7F,0x40,0x00},
  {0x42,0x61,0x51,0x49,0x46}, {0x21,0x41,0x45,0x4B,0x31},
  {0x18,0x14,0x12,0x7F,0x10}, {0x27,0x45,0x45,0x45,0x39},
  {0x3C,0x4A,0x49,0x49,0x30}, {0x01,0x71,0x09,0x05,0x03},
  {0x36,0x49,0x49,0x49,0x36}, {0x06,0x49,0x49,0x29,0x1E}
};

static const uint8_t font_upper[26][5] = {
  {0x7E,0x11,0x11,0x11,0x7E}, {0x7F,0x49,0x49,0x49,0x36},
  {0x3E,0x41,0x41,0x41,0x22}, {0x7F,0x41,0x41,0x22,0x1C},
  {0x7F,0x49,0x49,0x49,0x41}, {0x7F,0x09,0x09,0x09,0x01},
  {0x3E,0x41,0x49,0x49,0x7A}, {0x7F,0x08,0x08,0x08,0x7F},
  {0x00,0x41,0x7F,0x41,0x00}, {0x20,0x40,0x41,0x3F,0x01},
  {0x7F,0x08,0x14,0x22,0x41}, {0x7F,0x40,0x40,0x40,0x40},
  {0x7F,0x02,0x0C,0x02,0x7F}, {0x7F,0x04,0x08,0x10,0x7F},
  {0x3E,0x41,0x41,0x41,0x3E}, {0x7F,0x09,0x09,0x09,0x06},
  {0x3E,0x41,0x51,0x21,0x5E}, {0x7F,0x09,0x19,0x29,0x46},
  {0x46,0x49,0x49,0x49,0x31}, {0x01,0x01,0x7F,0x01,0x01},
  {0x3F,0x40,0x40,0x40,0x3F}, {0x1F,0x20,0x40,0x20,0x1F},
  {0x3F,0x40,0x38,0x40,0x3F}, {0x63,0x14,0x08,0x14,0x63},
  {0x07,0x08,0x70,0x08,0x07}, {0x61,0x51,0x49,0x45,0x43}
};

static const uint8_t glyph_space[5] = {0,0,0,0,0};
static const uint8_t glyph_colon[5] = {0,0x36,0x36,0,0};
static const uint8_t glyph_plus[5]  = {0x08,0x08,0x3E,0x08,0x08};
static const uint8_t glyph_minus[5] = {0x08,0x08,0x08,0x08,0x08};
static const uint8_t glyph_slash[5] = {0x20,0x10,0x08,0x04,0x02};

static const uint8_t *OLED_Font(char c)
{
  if ((c >= '0') && (c <= '9')) return font_digits[(uint8_t)(c - '0')];
  if ((c >= 'A') && (c <= 'Z')) return font_upper[(uint8_t)(c - 'A')];
  if (c == ':') return glyph_colon;
  if (c == '+') return glyph_plus;
  if (c == '-') return glyph_minus;
  if (c == '/') return glyph_slash;
  return glyph_space;
}

static HAL_StatusTypeDef OLED_Command(const uint8_t *commands, uint16_t length)
{
  uint8_t tx[32];
  if ((length + 1U) > sizeof(tx)) return HAL_ERROR;
  tx[0] = 0x00;
  memcpy(&tx[1], commands, length);
  return HAL_I2C_Master_Transmit(&hi2c1, OLED_ADDRESS, tx, length + 1U, 20U);
}

static void OLED_SetPixel(uint8_t x, uint8_t y)
{
  if ((x >= OLED_WIDTH) || (y >= OLED_HEIGHT)) return;
  oled_buffer[x + ((uint16_t)(y >> 3) * OLED_WIDTH)] |= (uint8_t)(1U << (y & 7U));
}

uint8_t OLED_Init(void)
{
  static const uint8_t init_sequence[] = {
    0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40,
    0x8D, 0x14, 0x20, 0x00, 0xA1, 0xC8, 0xDA, 0x12,
    0x81, 0x7F, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6,
    0xAF
  };

  oled_available = 0U;
  oled_refresh_pending = 0U;
  oled_page = 0U;
  oled_column = 0U;
  if (HAL_I2C_IsDeviceReady(&hi2c1, OLED_ADDRESS, 2U, 10U) != HAL_OK) return 0U;
  if (OLED_Command(init_sequence, sizeof(init_sequence)) != HAL_OK) return 0U;
  oled_available = 1U;
  OLED_Clear();
  OLED_Update();
  return 1U;
}

uint8_t OLED_IsAvailable(void)
{
  return oled_available;
}

void OLED_Clear(void)
{
  memset(oled_buffer, 0, sizeof(oled_buffer));
}

void OLED_DrawText6x8(uint8_t x, uint8_t y, const char *text)
{
  uint8_t column;
  uint8_t row;
  const uint8_t *glyph;

  while ((*text != '\0') && (x < (OLED_WIDTH - 5U))) {
    glyph = OLED_Font(*text++);
    for (column = 0U; column < 5U; ++column) {
      for (row = 0U; row < 7U; ++row) {
        if ((glyph[column] & (1U << row)) != 0U) OLED_SetPixel((uint8_t)(x + column), (uint8_t)(y + row));
      }
    }
    x = (uint8_t)(x + 6U);
  }
}

void OLED_DrawGlyph16(uint8_t x, uint8_t y, const uint8_t *glyph)
{
  uint8_t row;
  uint8_t column;
  uint16_t bits;
  for (row = 0U; row < 16U; ++row) {
    bits = (uint16_t)(((uint16_t)glyph[row * 2U] << 8) | glyph[row * 2U + 1U]);
    for (column = 0U; column < 16U; ++column) {
      if ((bits & (uint16_t)(0x8000U >> column)) != 0U) OLED_SetPixel((uint8_t)(x + column), (uint8_t)(y + row));
    }
  }
}

void OLED_Update(void)
{
  if (oled_available == 0U) return;
  if (oled_refresh_pending == 0U) {
    oled_page = 0U;
    oled_column = 0U;
    oled_refresh_pending = 1U;
  }
}

void OLED_Service(void)
{
  uint8_t commands[3];
  uint8_t tx[OLED_CHUNK_SIZE + 1U];
  uint8_t length;

  if ((oled_available == 0U) || (oled_refresh_pending == 0U)) return;

  commands[0] = (uint8_t)(0xB0U | oled_page);
  commands[1] = (uint8_t)(oled_column & 0x0FU);
  commands[2] = (uint8_t)(0x10U | (oled_column >> 4));
  if (OLED_Command(commands, sizeof(commands)) != HAL_OK) {
    oled_available = 0U;
    oled_refresh_pending = 0U;
    return;
  }

  tx[0] = 0x40U;
  length = (uint8_t)(((OLED_WIDTH - oled_column) < OLED_CHUNK_SIZE)
                     ? (OLED_WIDTH - oled_column) : OLED_CHUNK_SIZE);
  memcpy(&tx[1], &oled_buffer[(uint16_t)oled_page * OLED_WIDTH + oled_column], length);
  if (HAL_I2C_Master_Transmit(&hi2c1, OLED_ADDRESS, tx, (uint16_t)length + 1U, 5U) != HAL_OK) {
    oled_available = 0U;
    oled_refresh_pending = 0U;
    return;
  }

  oled_column = (uint8_t)(oled_column + length);
  if (oled_column >= OLED_WIDTH) {
    oled_column = 0U;
    ++oled_page;
    if (oled_page >= OLED_PAGES) {
      oled_page = 0U;
      oled_refresh_pending = 0U;
    }
  }
}
