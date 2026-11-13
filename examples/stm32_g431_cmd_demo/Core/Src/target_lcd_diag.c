#include "target_lcd_diag.h"

#include "main.h"

#include <stdbool.h>
#include <stdint.h>

#ifndef EFW_G431_LCD_DIAG
#define EFW_G431_LCD_DIAG 0
#endif

#if EFW_G431_LCD_DIAG

#define LCD_WIDTH 240u
#define LCD_HEIGHT 320u
#define LCD_HEARTBEAT_PERIOD_MS 250u

#define LCD_BLUE 0x001Fu
#define LCD_RED 0xF800u
#define LCD_GREEN 0x07E0u
#define LCD_WHITE 0xFFFFu

typedef struct {
    uint16_t reg;
    uint16_t value;
} target_lcd_reg_init_t;

static uint16_t g_lcd_heartbeat;
static uint16_t g_lcd_previous_x;

static const target_lcd_reg_init_t g_lcd_init[] = {
    { 0x00E3u, 0x3008u },
    { 0x00E7u, 0x0012u },
    { 0x00EFu, 0x1231u },
    { 0x0001u, 0x0000u },
    { 0x0002u, 0x0700u },
    { 0x0003u, 0x1030u },
    { 0x0004u, 0x0000u },
    { 0x0008u, 0x0207u },
    { 0x0009u, 0x0000u },
    { 0x000Au, 0x0000u },
    { 0x000Cu, 0x0000u },
    { 0x000Du, 0x0000u },
    { 0x000Fu, 0x0000u },
    { 0x0010u, 0x0000u },
    { 0x0011u, 0x0007u },
    { 0x0012u, 0x0000u },
    { 0x0013u, 0x0000u },
    { 0x0030u, 0x0007u },
    { 0x0031u, 0x0707u },
    { 0x0032u, 0x0006u },
    { 0x0035u, 0x0704u },
    { 0x0036u, 0x1F04u },
    { 0x0037u, 0x0004u },
    { 0x0038u, 0x0000u },
    { 0x0039u, 0x0706u },
    { 0x003Cu, 0x0701u },
    { 0x003Du, 0x000Fu },
    { 0x0050u, 0x0000u },
    { 0x0051u, 0x00EFu },
    { 0x0052u, 0x0000u },
    { 0x0053u, 0x013Fu },
    { 0x0060u, 0x2700u },
    { 0x0061u, 0x0001u },
    { 0x006Au, 0x0000u },
    { 0x0080u, 0x0000u },
    { 0x0081u, 0x0000u },
    { 0x0082u, 0x0000u },
    { 0x0083u, 0x0000u },
    { 0x0084u, 0x0000u },
    { 0x0085u, 0x0000u },
    { 0x0090u, 0x0010u },
    { 0x0092u, 0x0000u },
    { 0x0093u, 0x0003u }
};

static void target_lcd_pulse_wr(void)
{
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_5, GPIO_PIN_RESET);
    __NOP();
    __NOP();
    __NOP();
    __NOP();
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_5, GPIO_PIN_SET);
}

static void target_lcd_write_reg(uint16_t reg, uint16_t value)
{
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_9, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_8, GPIO_PIN_RESET);
    GPIOC->ODR = reg;
    target_lcd_pulse_wr();
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_8, GPIO_PIN_SET);
    GPIOC->ODR = value;
    target_lcd_pulse_wr();
}

static void target_lcd_write_ram_prepare(void)
{
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_9, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_8, GPIO_PIN_RESET);
    GPIOC->ODR = 0x0022u;
    target_lcd_pulse_wr();
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_8, GPIO_PIN_SET);
}

static void target_lcd_write_ram(uint16_t color)
{
    GPIOC->ODR = color;
    target_lcd_pulse_wr();
}

static void target_lcd_write_ram_end(void)
{
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_9, GPIO_PIN_SET);
}

static void target_lcd_set_window(uint16_t x,
                                  uint16_t y,
                                  uint16_t width,
                                  uint16_t height)
{
    target_lcd_write_reg(0x0050u, x);
    target_lcd_write_reg(0x0051u, (uint16_t)(x + width - 1u));
    target_lcd_write_reg(0x0052u, y);
    target_lcd_write_reg(0x0053u, (uint16_t)(y + height - 1u));
    target_lcd_write_reg(0x0020u, x);
    target_lcd_write_reg(0x0021u, y);
}

static void target_lcd_fill_rect(uint16_t x,
                                 uint16_t y,
                                 uint16_t width,
                                 uint16_t height,
                                 uint16_t color)
{
    uint32_t count;

    if (width == 0u || height == 0u ||
        x >= LCD_WIDTH || y >= LCD_HEIGHT ||
        width > LCD_WIDTH - x || height > LCD_HEIGHT - y) {
        return;
    }
    target_lcd_set_window(x, y, width, height);
    target_lcd_write_ram_prepare();
    count = (uint32_t)width * height;
    while (count-- != 0u) target_lcd_write_ram(color);
    target_lcd_write_ram_end();
}

static void target_lcd_gpio_init(void)
{
    GPIO_InitTypeDef gpio = {0};

    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_GPIOD_CLK_ENABLE();

    gpio.Pin = GPIO_PIN_All;
    gpio.Mode = GPIO_MODE_OUTPUT_PP;
    gpio.Pull = GPIO_NOPULL;
    gpio.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
    HAL_GPIO_Init(GPIOC, &gpio);

    gpio.Pin = GPIO_PIN_8;
    gpio.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_Init(GPIOA, &gpio);

    gpio.Pin = GPIO_PIN_5 | GPIO_PIN_8 | GPIO_PIN_9;
    HAL_GPIO_Init(GPIOB, &gpio);

    gpio.Pin = GPIO_PIN_2;
    gpio.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_Init(GPIOD, &gpio);

    HAL_GPIO_WritePin(GPIOC, GPIO_PIN_All, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(GPIOA, GPIO_PIN_8, GPIO_PIN_SET);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_5 | GPIO_PIN_8 | GPIO_PIN_9, GPIO_PIN_SET);
    HAL_GPIO_WritePin(GPIOD, GPIO_PIN_2, GPIO_PIN_RESET);
}

static void target_lcd_init_controller(void)
{
    uint16_t i;

    target_lcd_write_reg(0x0000u, 0x0001u);
    for (i = 0u; i < (uint16_t)(sizeof(g_lcd_init) / sizeof(g_lcd_init[0])); ++i) {
        target_lcd_write_reg(g_lcd_init[i].reg, g_lcd_init[i].value);
    }
    HAL_Delay(200u);
    target_lcd_write_reg(0x0010u, 0x1690u);
    target_lcd_write_reg(0x0011u, 0x0227u);
    HAL_Delay(50u);
    target_lcd_write_reg(0x0012u, 0x001Du);
    HAL_Delay(50u);
    target_lcd_write_reg(0x0013u, 0x0800u);
    target_lcd_write_reg(0x0029u, 0x0014u);
    target_lcd_write_reg(0x002Bu, 0x000Bu);
    HAL_Delay(50u);
    target_lcd_write_reg(0x0003u, 0x1018u);
    HAL_Delay(50u);
    target_lcd_write_reg(0x0007u, 0x0173u);
}

static void target_lcd_diag_led(uint16_t heartbeat)
{
    uint16_t led_mask;
    uint16_t odr;

    led_mask = (uint16_t)(1u << (heartbeat % 8u));
    odr = (uint16_t)(GPIOC->ODR & 0x00FFu);
    odr |= (uint16_t)((uint16_t)(~led_mask) << 8u);
    HAL_GPIO_WritePin(GPIOD, GPIO_PIN_2, GPIO_PIN_SET);
    GPIOC->ODR = odr;
    HAL_GPIO_WritePin(GPIOD, GPIO_PIN_2, GPIO_PIN_RESET);
}

static efw_status_t target_lcd_heartbeat_task(void *ctx)
{
    uint16_t x;
    uint16_t color;

    EFW_UNUSED(ctx);
    x = (uint16_t)(4u + (uint16_t)(g_lcd_heartbeat % 10u) * 22u);
    color = (g_lcd_heartbeat & 1u) != 0u ? LCD_GREEN : LCD_RED;
    target_lcd_diag_led(g_lcd_heartbeat);
    target_lcd_fill_rect(g_lcd_previous_x, 24u, 20u, 20u, LCD_BLUE);
    target_lcd_fill_rect(x, 24u, 20u, 20u, color);
    g_lcd_previous_x = x;
    ++g_lcd_heartbeat;
    return EFW_OK;
}

static const efw_scheduler_task_descriptor_t g_lcd_heartbeat_task = {
    .name = "lcd.heartbeat",
    .fn = target_lcd_heartbeat_task,
    .ctx = 0,
    .config = {
        .period_ms = LCD_HEARTBEAT_PERIOD_MS,
        .deadline_ms = 0u,
        .budget_us = 0u,
        .criticality = EFW_SCHEDULER_CRITICALITY_BEST_EFFORT,
        .overrun_policy = EFW_SCHEDULER_OVERRUN_RECORD,
        .callback_failure_policy = EFW_SCHEDULER_CALLBACK_FAILURE_RECORD
    }
};

efw_status_t target_lcd_diag_init(void)
{
    target_lcd_gpio_init();
    target_lcd_init_controller();
    target_lcd_fill_rect(0u, 0u, LCD_WIDTH, LCD_HEIGHT, LCD_BLUE);
    target_lcd_fill_rect(4u, 24u, 20u, 20u, LCD_RED);
    target_lcd_diag_led(0u);
    g_lcd_previous_x = 4u;
    g_lcd_heartbeat = 0u;
    return EFW_OK;
}

const efw_scheduler_task_descriptor_t *target_lcd_diag_task(void)
{
    return &g_lcd_heartbeat_task;
}

#else

efw_status_t target_lcd_diag_init(void)
{
    return EFW_ERR_UNSUPPORTED;
}

const efw_scheduler_task_descriptor_t *target_lcd_diag_task(void)
{
    return 0;
}

#endif
