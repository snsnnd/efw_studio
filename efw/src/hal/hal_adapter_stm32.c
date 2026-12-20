/**
 * @file    hal_adapter_stm32.c
 * @brief   STM32 HAL 适配层实现
 */

#include "efw/hal/hal_adapter.h"

#include "efw/core/config.h"

#if EFW_ENABLE_HAL_STM32 && EFW_BACKEND_STM32

#include <string.h>
#include "efw/platform/platform.h"

static efw_status_t efw_hal_stm32_status(HAL_StatusTypeDef status)
{
    if (status == HAL_OK) return EFW_OK;
    if (status == HAL_BUSY) return EFW_ERR_BUSY;
    return EFW_ERR_IO;
}

static uint32_t efw_hal_stm32_time_us(void)
{
    uint32_t milliseconds;
    uint32_t milliseconds_after;
    uint32_t load;
    uint32_t value;
    uint32_t cycles_per_us;

    do {
        milliseconds = HAL_GetTick();
        load = SysTick->LOAD;
        value = SysTick->VAL;
        milliseconds_after = HAL_GetTick();
    } while (milliseconds != milliseconds_after);

    cycles_per_us = SystemCoreClock / 1000000U;
    if ((load == 0U) || (value > load) || (cycles_per_us == 0U)) {
        return milliseconds * 1000U;
    }
    return (milliseconds * 1000U) + ((load - value) / cycles_per_us);
}

/* ==================================================================
 *  GPIO 适配实现
 * ================================================================== */

// GPIO 端口映射表
static const struct {
    const char *name;
    GPIO_TypeDef *port;
} gpio_port_map[] = {
    {"GPIOA", GPIOA},
    {"GPIOB", GPIOB},
    {"GPIOC", GPIOC},
    {"GPIOD", GPIOD},
    {"GPIOE", GPIOE},
#ifdef GPIOF
    {"GPIOF", GPIOF},
#endif
#ifdef GPIOG
    {"GPIOG", GPIOG},
#endif
#ifdef GPIOH
    {"GPIOH", GPIOH},
#endif
    {NULL, NULL}
};

/* Parse "P<port><pin>" with a complete, 1-2 digit pin in 0..15.  Reading past
 * the terminator or shifting by >= 32 is undefined behaviour, so validate the
 * whole name before doing any arithmetic. */
static uint16_t gpio_pin_from_name(const char *name) {
    const char *digits;
    unsigned pin = 0u;
    size_t digit_count = 0u;

    if (!name || name[0] != 'P' || name[1] == '\0') return 0;
    digits = name + 2;
    while (digits[digit_count] >= '0' && digits[digit_count] <= '9') {
        pin = pin * 10u + (unsigned)(digits[digit_count] - '0');
        ++digit_count;
        if (digit_count > 2u) return 0;
    }
    if (digit_count == 0u || digits[digit_count] != '\0') return 0;
    if (pin > 15u) return 0;
    return (uint16_t)(1u << pin);
}

static GPIO_TypeDef* gpio_port_from_name(const char *name) {
    char port_name[8] = "GPIO";

    // 解析 "PA0" -> GPIOA；name[1] 已确认存在。
    if (!name || name[0] != 'P' || name[1] == '\0') return NULL;
    port_name[4] = name[1];
    port_name[5] = '\0';

    for (int i = 0; gpio_port_map[i].name; i++) {
        if (strcmp(gpio_port_map[i].name, port_name) == 0) {
            return gpio_port_map[i].port;
        }
    }
    return NULL;
}

efw_status_t efw_hal_gpio_init(efw_hal_gpio_t *gpio, const char *name) {
    if (!gpio || !name) return EFW_ERR_INVALID;
    
    gpio->name = name;
    gpio->resource_id = NULL;
    gpio->port = gpio_port_from_name(name);
    gpio->pin = gpio_pin_from_name(name);
    
    if (!gpio->port || !gpio->pin) {
        return EFW_ERR_INVALID;
    }
    
    // 使能 GPIO 时钟
    if (gpio->port == GPIOA) __HAL_RCC_GPIOA_CLK_ENABLE();
    else if (gpio->port == GPIOB) __HAL_RCC_GPIOB_CLK_ENABLE();
    else if (gpio->port == GPIOC) __HAL_RCC_GPIOC_CLK_ENABLE();
    else if (gpio->port == GPIOD) __HAL_RCC_GPIOD_CLK_ENABLE();
    else if (gpio->port == GPIOE) __HAL_RCC_GPIOE_CLK_ENABLE();
#ifdef GPIOF
    else if (gpio->port == GPIOF) {
#ifdef __HAL_RCC_GPIOF_CLK_ENABLE
        __HAL_RCC_GPIOF_CLK_ENABLE();
#else
        return EFW_ERR_UNSUPPORTED;
#endif
    }
#endif
#ifdef GPIOG
    else if (gpio->port == GPIOG) {
#ifdef __HAL_RCC_GPIOG_CLK_ENABLE
        __HAL_RCC_GPIOG_CLK_ENABLE();
#else
        return EFW_ERR_UNSUPPORTED;
#endif
    }
#endif
#ifdef GPIOH
    else if (gpio->port == GPIOH) {
#ifdef __HAL_RCC_GPIOH_CLK_ENABLE
        __HAL_RCC_GPIOH_CLK_ENABLE();
#else
        return EFW_ERR_UNSUPPORTED;
#endif
    }
#endif

    return EFW_OK;
}

efw_status_t efw_hal_gpio_bind(efw_hal_gpio_t *gpio, const efw_hal_resource_ref_t *resource) {
    if (!gpio || !resource || !resource->id || !resource->physical_name ||
        resource->id[0] == '\0' || resource->physical_name[0] == '\0') {
        return EFW_ERR_INVALID;
    }
    gpio->name = resource->physical_name;
    gpio->resource_id = resource->id;
    gpio->port = gpio_port_from_name(resource->physical_name);
    gpio->pin = gpio_pin_from_name(resource->physical_name);
    if (!gpio->port || !gpio->pin) return EFW_ERR_INVALID;
    return EFW_OK;
}

uint8_t efw_hal_gpio_read(const efw_hal_gpio_t *gpio) {
    if (!gpio || !gpio->port) return 0;
    return HAL_GPIO_ReadPin(gpio->port, gpio->pin) ? 1 : 0;
}

void efw_hal_gpio_write(efw_hal_gpio_t *gpio, uint8_t value) {
    if (!gpio || !gpio->port) return;
    HAL_GPIO_WritePin(gpio->port, gpio->pin, value ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

void efw_hal_gpio_toggle(efw_hal_gpio_t *gpio) {
    if (!gpio || !gpio->port) return;
    HAL_GPIO_TogglePin(gpio->port, gpio->pin);
}

/* ==================================================================
 *  ADC 适配实现
 * ================================================================== */

efw_status_t efw_hal_adc_init(efw_hal_adc_t *adc, const char *name) {
    if (!adc || !name) return EFW_ERR_INVALID;
    adc->name = name;
    adc->async_request = 0;
#if !defined(HAL_ADC_MODULE_ENABLED)
    return EFW_ERR_UNSUPPORTED;
#else
    // ADC 初始化需要在 CubeMX 或用户代码中完成
    return EFW_OK;
#endif
}

#if defined(HAL_ADC_MODULE_ENABLED)

uint16_t efw_hal_adc_read(const efw_hal_adc_t *adc) {
    if (!adc || !adc->hadc) return 0;
    
    HAL_ADC_Start(adc->hadc);
    HAL_ADC_PollForConversion(adc->hadc, 10);
    uint16_t value = (uint16_t)HAL_ADC_GetValue(adc->hadc);
    HAL_ADC_Stop(adc->hadc);
    
    return value;
}

uint32_t efw_hal_adc_read_voltage(const efw_hal_adc_t *adc) {
    uint16_t raw = efw_hal_adc_read(adc);
    // 假设 3.3V 参考电压，12位分辨率
    return (uint32_t)(raw * 3300 / 4095);
}

#else

uint16_t efw_hal_adc_read(const efw_hal_adc_t *adc) {
    (void)adc;
    return 0;
}

uint32_t efw_hal_adc_read_voltage(const efw_hal_adc_t *adc) {
    (void)adc;
    return 0;
}

#endif

#if defined(HAL_ADC_MODULE_ENABLED)

efw_status_t efw_hal_adc_async_start(void *ctx,
                                     efw_hal_async_request_t *request)
{
    efw_hal_adc_t *adc = (efw_hal_adc_t *)ctx;
    HAL_StatusTypeDef status;
    efw_status_t claim_status;
    uint32_t sample_count;

    if (!adc || !adc->hadc || !request ||
        request->direction != EFW_HAL_ASYNC_READ ||
        (request->length != 0u && !request->buffer)) {
        return EFW_ERR_INVALID;
    }
    if (request->length == 0u) {
        return efw_hal_async_complete(request, 0u);
    }
    if ((request->length % sizeof(uint32_t)) != 0u) {
        return EFW_ERR_RANGE;
    }
    sample_count = request->length / sizeof(uint32_t);
    claim_status = efw_hal_async_slot_claim(&adc->async_request, request);
    if (claim_status != EFW_OK) return claim_status;
    status = HAL_ADC_Start_DMA(adc->hadc, (uint32_t *)request->buffer,
                               sample_count);
    if (status != HAL_OK) {
        efw_hal_async_slot_release(&adc->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

efw_status_t efw_hal_adc_async_cancel(void *ctx,
                                      efw_hal_async_request_t *request)
{
    efw_hal_adc_t *adc = (efw_hal_adc_t *)ctx;
    HAL_StatusTypeDef status;

    if (!adc || !adc->hadc || !request) return EFW_ERR_INVALID;
    if (!efw_hal_async_slot_matches(&adc->async_request, request)) {
        return EFW_ERR_INVALID_STATE;
    }
    status = HAL_ADC_Stop_DMA(adc->hadc);
    if (status == HAL_OK) {
        efw_hal_async_slot_release(&adc->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

void efw_hal_adc_dma_complete(efw_hal_adc_t *adc)
{
    if (!adc) return;
    efw_hal_async_slot_finish(&adc->async_request, true, EFW_HAL_ASYNC_READ,
                         EFW_OK, true, 0u);
}

void efw_hal_adc_dma_error(efw_hal_adc_t *adc)
{
    if (!adc) return;
    efw_hal_async_slot_finish(&adc->async_request, true, EFW_HAL_ASYNC_READ,
                         EFW_ERR_IO, false, 0u);
}

#else

efw_status_t efw_hal_adc_async_start(void *ctx,
                                     efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

efw_status_t efw_hal_adc_async_cancel(void *ctx,
                                      efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

void efw_hal_adc_dma_complete(efw_hal_adc_t *adc) { (void)adc; }
void efw_hal_adc_dma_error(efw_hal_adc_t *adc) { (void)adc; }

#endif

/* ==================================================================
 *  PWM 适配实现
 * ================================================================== */

efw_status_t efw_hal_pwm_init(efw_hal_pwm_t *pwm, const char *name, uint32_t freq) {
    if (!pwm || !name) return EFW_ERR_INVALID;
    pwm->name = name;
    pwm->frequency = freq;
    pwm->duty = 0;
    return EFW_OK;
}

void efw_hal_pwm_set_duty(efw_hal_pwm_t *pwm, uint32_t duty) {
    if (!pwm || !pwm->htim) return;
    
    pwm->duty = duty;
    uint32_t period = __HAL_TIM_GET_AUTORELOAD(pwm->htim);
    uint32_t pulse = (period * duty) / 10000;
    
    __HAL_TIM_SET_COMPARE(pwm->htim, pwm->channel, pulse);
}

void efw_hal_pwm_start(efw_hal_pwm_t *pwm) {
    if (!pwm || !pwm->htim) return;
    HAL_TIM_PWM_Start(pwm->htim, pwm->channel);
}

void efw_hal_pwm_stop(efw_hal_pwm_t *pwm) {
    if (!pwm || !pwm->htim) return;
    HAL_TIM_PWM_Stop(pwm->htim, pwm->channel);
}

/* ==================================================================
 *  UART 适配实现
 * ================================================================== */

efw_status_t efw_hal_uart_init(efw_hal_uart_t *uart, const char *name, uint32_t baud) {
    if (!uart || !name) return EFW_ERR_INVALID;
    uart->name = name;
    uart->baudrate = baud;
    uart->async_request = 0;
    return EFW_OK;
}

efw_status_t efw_hal_uart_send(efw_hal_uart_t *uart, const uint8_t *data, uint16_t len) {
    if (!uart || !uart->huart || (!data && len != 0u)) return EFW_ERR_INVALID;
    if (len == 0u) return EFW_OK;
    
    HAL_StatusTypeDef status = HAL_UART_Transmit(uart->huart, (uint8_t*)data, len, 100);
    return (status == HAL_OK) ? EFW_OK : EFW_ERR_IO;
}

efw_status_t efw_hal_uart_receive(efw_hal_uart_t *uart, uint8_t *data, uint16_t len, uint16_t *actual) {
    if (!uart || !uart->huart || !data || !actual) return EFW_ERR_INVALID;
    
    uint16_t received = 0;
    HAL_StatusTypeDef status = HAL_UART_Receive(uart->huart, data, len, 10);
    
    if (status == HAL_OK) {
        received = len;
    } else if (status == HAL_TIMEOUT) {
        received = (uart->huart->RxXferSize >= uart->huart->RxXferCount) ?
                   (uint16_t)(uart->huart->RxXferSize - uart->huart->RxXferCount) : 0u;
    }
    
    *actual = received;
    return (status == HAL_OK || status == HAL_TIMEOUT) ? EFW_OK : EFW_ERR_IO;
}

efw_status_t efw_hal_uart_async_start(void *ctx, efw_hal_async_request_t *request)
{
    efw_hal_uart_t *uart = (efw_hal_uart_t *)ctx;
    HAL_StatusTypeDef status;
    efw_status_t claim_status;

    if (!uart || !uart->huart || !request ||
        (request->length != 0u && !request->buffer)) {
        return EFW_ERR_INVALID;
    }
    if (request->length == 0u) {
        return efw_hal_async_complete(request, 0u);
    }

    claim_status = efw_hal_async_slot_claim(&uart->async_request, request);
    if (claim_status != EFW_OK) return claim_status;

    if (request->direction == EFW_HAL_ASYNC_WRITE) {
        status = HAL_UART_Transmit_DMA(uart->huart,
                                       (uint8_t *)request->buffer,
                                       request->length);
    } else {
        status = HAL_UART_Receive_DMA(uart->huart,
                                      (uint8_t *)request->buffer,
                                      request->length);
    }
    if (status != HAL_OK) {
        efw_hal_async_slot_release(&uart->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

efw_status_t efw_hal_uart_async_cancel(void *ctx, efw_hal_async_request_t *request)
{
    efw_hal_uart_t *uart = (efw_hal_uart_t *)ctx;
    HAL_StatusTypeDef status;

    if (!uart || !uart->huart || !request) return EFW_ERR_INVALID;
    if (!efw_hal_async_slot_matches(&uart->async_request, request)) {
        return EFW_ERR_INVALID_STATE;
    }

    if (request->direction == EFW_HAL_ASYNC_WRITE) {
        status = HAL_UART_AbortTransmit(uart->huart);
    } else {
        status = HAL_UART_AbortReceive(uart->huart);
    }
    if (status == HAL_OK) {
        efw_hal_async_slot_release(&uart->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

void efw_hal_uart_dma_tx_complete(efw_hal_uart_t *uart)
{
    if (!uart) return;
    efw_hal_async_slot_finish(&uart->async_request, true, EFW_HAL_ASYNC_WRITE,
                         EFW_OK, true, 0u);
}

void efw_hal_uart_dma_rx_complete(efw_hal_uart_t *uart)
{
    if (!uart) return;
    efw_hal_async_slot_finish(&uart->async_request, true, EFW_HAL_ASYNC_READ,
                         EFW_OK, true, 0u);
}

void efw_hal_uart_dma_error(efw_hal_uart_t *uart)
{
    if (!uart) return;
    efw_hal_async_slot_finish(&uart->async_request, false, EFW_HAL_ASYNC_READ,
                         EFW_ERR_IO, false, 0u);
}

/* ==================================================================
 *  I2C 适配实现
 * ================================================================== */

efw_status_t efw_hal_i2c_init(efw_hal_i2c_t *i2c, const char *name, uint32_t speed) {
    if (!i2c || !name) return EFW_ERR_INVALID;
    i2c->name = name;
    i2c->speed = speed;
    i2c->async_request = 0;
    i2c->async_address = 0u;
    return EFW_OK;
}

efw_status_t efw_hal_i2c_write(efw_hal_i2c_t *i2c, uint8_t addr, const uint8_t *data, uint16_t len) {
#if defined(HAL_I2C_MODULE_ENABLED)
    if (!i2c || !i2c->hi2c || !data) return EFW_ERR_INVALID;
    
    HAL_StatusTypeDef status = HAL_I2C_Master_Transmit(i2c->hi2c, addr << 1, (uint8_t*)data, len, 100);
    return (status == HAL_OK) ? EFW_OK : EFW_ERR_IO;
#else
    (void)i2c;
    (void)addr;
    (void)data;
    (void)len;
    return EFW_ERR_UNSUPPORTED;
#endif
}

efw_status_t efw_hal_i2c_read(efw_hal_i2c_t *i2c, uint8_t addr, uint8_t *data, uint16_t len) {
#if defined(HAL_I2C_MODULE_ENABLED)
    if (!i2c || !i2c->hi2c || !data) return EFW_ERR_INVALID;
    
    HAL_StatusTypeDef status = HAL_I2C_Master_Receive(i2c->hi2c, addr << 1, data, len, 100);
    return (status == HAL_OK) ? EFW_OK : EFW_ERR_IO;
#else
    (void)i2c;
    (void)addr;
    (void)data;
    (void)len;
    return EFW_ERR_UNSUPPORTED;
#endif
}

#if defined(HAL_I2C_MODULE_ENABLED)

efw_status_t efw_hal_i2c_async_start(void *ctx,
                                      efw_hal_async_request_t *request)
{
    efw_hal_i2c_t *i2c = (efw_hal_i2c_t *)ctx;
    const efw_hal_i2c_async_options_t *options;
    HAL_StatusTypeDef status;
    efw_status_t claim_status;
    efw_platform_critical_state_t critical_state;

    if (!i2c || !i2c->hi2c || !request ||
        (request->length != 0u && !request->buffer)) {
        return EFW_ERR_INVALID;
    }
    if (request->length == 0u) {
        return efw_hal_async_complete(request, 0u);
    }
    options = (const efw_hal_i2c_async_options_t *)
        efw_hal_async_request_get_context(request);
    if (!options || options->address > 0x7fu) return EFW_ERR_INVALID;

    claim_status = efw_hal_async_slot_claim(&i2c->async_request, request);
    if (claim_status != EFW_OK) return claim_status;
    critical_state = efw_platform_critical_enter();
    i2c->async_address = (uint16_t)(options->address << 1);
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);

    if (request->direction == EFW_HAL_ASYNC_WRITE) {
        status = HAL_I2C_Master_Transmit_DMA(
            i2c->hi2c, i2c->async_address, (uint8_t *)request->buffer,
            request->length);
    } else {
        status = HAL_I2C_Master_Receive_DMA(
            i2c->hi2c, i2c->async_address, (uint8_t *)request->buffer,
            request->length);
    }
    if (status != HAL_OK) {
        efw_hal_async_slot_release(&i2c->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

efw_status_t efw_hal_i2c_async_cancel(void *ctx,
                                       efw_hal_async_request_t *request)
{
    efw_hal_i2c_t *i2c = (efw_hal_i2c_t *)ctx;
    HAL_StatusTypeDef status;
    uint16_t address;
    efw_platform_critical_state_t critical_state;

    if (!i2c || !i2c->hi2c || !request) return EFW_ERR_INVALID;
    if (!efw_hal_async_slot_matches(&i2c->async_request, request)) {
        return EFW_ERR_INVALID_STATE;
    }
    critical_state = efw_platform_critical_enter();
    address = i2c->async_address;
    efw_platform_critical_exit(critical_state);
    status = HAL_I2C_Master_Abort_IT(i2c->hi2c, address);
    if (status == HAL_OK) {
        efw_hal_async_slot_release(&i2c->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

void efw_hal_i2c_dma_tx_complete(efw_hal_i2c_t *i2c)
{
    if (!i2c) return;
    efw_hal_async_slot_finish(&i2c->async_request, true, EFW_HAL_ASYNC_WRITE,
                         EFW_OK, true, 0u);
}

void efw_hal_i2c_dma_rx_complete(efw_hal_i2c_t *i2c)
{
    if (!i2c) return;
    efw_hal_async_slot_finish(&i2c->async_request, true, EFW_HAL_ASYNC_READ,
                         EFW_OK, true, 0u);
}

void efw_hal_i2c_dma_error(efw_hal_i2c_t *i2c)
{
    if (!i2c) return;
    efw_hal_async_slot_finish(&i2c->async_request, false, EFW_HAL_ASYNC_READ,
                         EFW_ERR_IO, false, 0u);
}

#else

efw_status_t efw_hal_i2c_async_start(void *ctx,
                                      efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

efw_status_t efw_hal_i2c_async_cancel(void *ctx,
                                       efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

void efw_hal_i2c_dma_tx_complete(efw_hal_i2c_t *i2c) { (void)i2c; }
void efw_hal_i2c_dma_rx_complete(efw_hal_i2c_t *i2c) { (void)i2c; }
void efw_hal_i2c_dma_error(efw_hal_i2c_t *i2c) { (void)i2c; }

#endif

/* ==================================================================
 *  SPI 适配实现
 * ================================================================== */

efw_status_t efw_hal_spi_init(efw_hal_spi_t *spi, const char *name, uint32_t speed) {
    if (!spi || !name) return EFW_ERR_INVALID;
    spi->name = name;
    spi->speed = speed;
    spi->async_request = 0;
#if !defined(HAL_SPI_MODULE_ENABLED)
    return EFW_ERR_UNSUPPORTED;
#else
    return EFW_OK;
#endif
}

#if defined(HAL_SPI_MODULE_ENABLED)

efw_status_t efw_hal_spi_transfer(efw_hal_spi_t *spi, const uint8_t *tx, uint8_t *rx, uint16_t len) {
    if (!spi || !spi->hspi) return EFW_ERR_INVALID;
    
    HAL_StatusTypeDef status = HAL_SPI_TransmitReceive(spi->hspi, (uint8_t*)tx, rx, len, 100);
    return (status == HAL_OK) ? EFW_OK : EFW_ERR_IO;
}

#else

efw_status_t efw_hal_spi_transfer(efw_hal_spi_t *spi, const uint8_t *tx, uint8_t *rx, uint16_t len) {
    (void)spi;
    (void)tx;
    (void)rx;
    (void)len;
    return EFW_ERR_UNSUPPORTED;
}

#endif

#if defined(HAL_SPI_MODULE_ENABLED)

efw_status_t efw_hal_spi_async_start(void *ctx,
                                     efw_hal_async_request_t *request)
{
    efw_hal_spi_t *spi = (efw_hal_spi_t *)ctx;
    const efw_hal_spi_async_buffers_t *buffers;
    HAL_StatusTypeDef status;
    efw_status_t claim_status;

    if (!spi || !spi->hspi || !request ||
        (request->length != 0u && !request->buffer)) {
        return EFW_ERR_INVALID;
    }
    if (request->length == 0u) {
        return efw_hal_async_complete(request, 0u);
    }

    claim_status = efw_hal_async_slot_claim(&spi->async_request, request);
    if (claim_status != EFW_OK) return claim_status;
    buffers = (const efw_hal_spi_async_buffers_t *)
        efw_hal_async_request_get_context(request);
    if (buffers) {
        if (!buffers->tx_buffer || !buffers->rx_buffer) {
            efw_hal_async_slot_release(&spi->async_request, request);
            return EFW_ERR_INVALID;
        }
        status = HAL_SPI_TransmitReceive_DMA(
            spi->hspi, buffers->tx_buffer, buffers->rx_buffer,
            request->length);
    } else if (request->direction == EFW_HAL_ASYNC_WRITE) {
        status = HAL_SPI_Transmit_DMA(
            spi->hspi, (const uint8_t *)request->buffer, request->length);
    } else {
        status = HAL_SPI_Receive_DMA(
            spi->hspi, (uint8_t *)request->buffer, request->length);
    }
    if (status != HAL_OK) {
        efw_hal_async_slot_release(&spi->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

efw_status_t efw_hal_spi_async_cancel(void *ctx,
                                       efw_hal_async_request_t *request)
{
    efw_hal_spi_t *spi = (efw_hal_spi_t *)ctx;
    HAL_StatusTypeDef status;

    if (!spi || !spi->hspi || !request) return EFW_ERR_INVALID;
    if (!efw_hal_async_slot_matches(&spi->async_request, request)) {
        return EFW_ERR_INVALID_STATE;
    }
    status = HAL_SPI_Abort_IT(spi->hspi);
    if (status == HAL_OK) {
        efw_hal_async_slot_release(&spi->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

void efw_hal_spi_dma_complete(efw_hal_spi_t *spi)
{
    if (!spi) return;
    efw_hal_async_slot_finish(&spi->async_request, false, EFW_HAL_ASYNC_READ,
                         EFW_OK, true, 0u);
}

void efw_hal_spi_dma_error(efw_hal_spi_t *spi)
{
    if (!spi) return;
    efw_hal_async_slot_finish(&spi->async_request, false, EFW_HAL_ASYNC_READ,
                         EFW_ERR_IO, false, 0u);
}

#else

efw_status_t efw_hal_spi_async_start(void *ctx,
                                     efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

efw_status_t efw_hal_spi_async_cancel(void *ctx,
                                       efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

void efw_hal_spi_dma_complete(efw_hal_spi_t *spi) { (void)spi; }
void efw_hal_spi_dma_error(efw_hal_spi_t *spi) { (void)spi; }

#endif

/* ==================================================================
 *  定时器适配实现
 * ================================================================== */

efw_status_t efw_hal_timer_init(efw_hal_timer_t *timer, const char *name, uint32_t period_us) {
    if (!timer || !name) return EFW_ERR_INVALID;
    timer->name = name;
    timer->period_us = period_us;
    timer->async_request = 0;
    return EFW_OK;
}

void efw_hal_timer_start(efw_hal_timer_t *timer) {
    if (!timer || !timer->htim) return;
    HAL_TIM_Base_Start_IT(timer->htim);
}

void efw_hal_timer_stop(efw_hal_timer_t *timer) {
    if (!timer || !timer->htim) return;
    HAL_TIM_Base_Stop_IT(timer->htim);
}

#if defined(HAL_TIM_MODULE_ENABLED)

efw_status_t efw_hal_timer_async_start(void *ctx,
                                       efw_hal_async_request_t *request)
{
    efw_hal_timer_t *timer = (efw_hal_timer_t *)ctx;
    HAL_StatusTypeDef status;
    efw_status_t claim_status;

    if (!timer || !timer->htim || !request ||
        request->direction != EFW_HAL_ASYNC_READ ||
        request->length != 0u || request->buffer) {
        return EFW_ERR_INVALID;
    }
    claim_status = efw_hal_async_slot_claim(&timer->async_request, request);
    if (claim_status != EFW_OK) return claim_status;
    status = HAL_TIM_Base_Start_IT(timer->htim);
    if (status != HAL_OK) {
        efw_hal_async_slot_release(&timer->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

efw_status_t efw_hal_timer_async_cancel(void *ctx,
                                        efw_hal_async_request_t *request)
{
    efw_hal_timer_t *timer = (efw_hal_timer_t *)ctx;
    HAL_StatusTypeDef status;

    if (!timer || !timer->htim || !request) return EFW_ERR_INVALID;
    if (!efw_hal_async_slot_matches(&timer->async_request, request)) {
        return EFW_ERR_INVALID_STATE;
    }
    status = HAL_TIM_Base_Stop_IT(timer->htim);
    if (status == HAL_OK) {
        efw_hal_async_slot_release(&timer->async_request, request);
    }
    return efw_hal_stm32_status(status);
}

void efw_hal_timer_async_complete(efw_hal_timer_t *timer)
{
    HAL_StatusTypeDef stop_status;

    if (!timer || !timer->htim) return;
    if (!efw_hal_async_slot_has_request(&timer->async_request)) return;
    stop_status = HAL_TIM_Base_Stop_IT(timer->htim);
    efw_hal_async_slot_finish(&timer->async_request, false, EFW_HAL_ASYNC_READ,
                         stop_status == HAL_OK ? EFW_OK : EFW_ERR_IO,
                         false, 0u);
}

void efw_hal_timer_async_error(efw_hal_timer_t *timer)
{
    HAL_StatusTypeDef stop_status;

    if (!timer) return;
    if (!efw_hal_async_slot_has_request(&timer->async_request)) return;
    if (timer->htim) {
        stop_status = HAL_TIM_Base_Stop_IT(timer->htim);
        if (stop_status != HAL_OK) {
            efw_hal_async_slot_finish(&timer->async_request, false,
                                 EFW_HAL_ASYNC_READ, EFW_ERR_IO, false, 0u);
            return;
        }
    }
    efw_hal_async_slot_finish(&timer->async_request, false, EFW_HAL_ASYNC_READ,
                         EFW_ERR_IO, false, 0u);
}

#else

efw_status_t efw_hal_timer_async_start(void *ctx,
                                       efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

efw_status_t efw_hal_timer_async_cancel(void *ctx,
                                        efw_hal_async_request_t *request)
{
    (void)ctx;
    (void)request;
    return EFW_ERR_UNSUPPORTED;
}

void efw_hal_timer_async_complete(efw_hal_timer_t *timer) { (void)timer; }
void efw_hal_timer_async_error(efw_hal_timer_t *timer) { (void)timer; }

#endif

/* ==================================================================
 *  系统函数实现
 * ================================================================== */

uint32_t efw_hal_get_time_us(void) {
    return efw_hal_stm32_time_us();
}

void efw_hal_delay_ms(uint32_t ms) {
    HAL_Delay(ms);
}

void efw_hal_delay_us(uint32_t us) {
    uint32_t start = efw_hal_get_time_us();
    while ((efw_hal_get_time_us() - start) < us) {
        // 忙等待
    }
}

#endif /* EFW_ENABLE_HAL_STM32 && EFW_BACKEND_STM32 */
