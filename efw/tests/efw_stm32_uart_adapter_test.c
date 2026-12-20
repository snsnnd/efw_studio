#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "efw/io.h"
#include "efw/platform/host.h"
#include "efw/hal/hal_adapter.h"

#include <string.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

GPIO_TypeDef efw_fake_gpioa;
GPIO_TypeDef efw_fake_gpiob;
GPIO_TypeDef efw_fake_gpioc;
GPIO_TypeDef efw_fake_gpiod;
GPIO_TypeDef efw_fake_gpioe;
USART_TypeDef efw_fake_usart3;
SysTick_Type efw_fake_systick;
uint32_t SystemCoreClock = 72000000U;

static HAL_StatusTypeDef fake_sync_receive_status;
static HAL_StatusTypeDef fake_tx_dma_status;
static HAL_StatusTypeDef fake_rx_dma_status;
static HAL_StatusTypeDef fake_abort_tx_status;
static HAL_StatusTypeDef fake_abort_rx_status;
static HAL_StatusTypeDef fake_i2c_tx_dma_status;
static HAL_StatusTypeDef fake_i2c_rx_dma_status;
static HAL_StatusTypeDef fake_i2c_abort_status;
static HAL_StatusTypeDef fake_spi_tx_dma_status;
static HAL_StatusTypeDef fake_spi_rx_dma_status;
static HAL_StatusTypeDef fake_spi_tx_rx_dma_status;
static HAL_StatusTypeDef fake_spi_abort_status;
static HAL_StatusTypeDef fake_adc_start_dma_status;
static HAL_StatusTypeDef fake_adc_stop_dma_status;
static HAL_StatusTypeDef fake_timer_stop_status;
static uint32_t fake_tick;
static uint32_t fake_sync_tx_calls;
static uint32_t fake_tx_dma_calls;
static uint32_t fake_rx_dma_calls;
static uint32_t fake_abort_tx_calls;
static uint32_t fake_abort_rx_calls;
static uint32_t fake_i2c_tx_dma_calls;
static uint32_t fake_i2c_rx_dma_calls;
static uint32_t fake_i2c_abort_calls;
static uint32_t fake_spi_tx_dma_calls;
static uint32_t fake_spi_rx_dma_calls;
static uint32_t fake_spi_tx_rx_dma_calls;
static uint32_t fake_spi_abort_calls;
static uint32_t fake_adc_start_dma_calls;
static uint32_t fake_adc_stop_dma_calls;
static uint32_t fake_timer_start_calls;
static uint32_t fake_timer_stop_calls;
static const uint8_t *fake_tx_dma_data;
static uint8_t *fake_rx_dma_data;
static uint16_t fake_tx_dma_length;
static uint16_t fake_rx_dma_length;
static uint16_t fake_i2c_dma_address;
static const uint8_t *fake_i2c_tx_dma_data;
static uint8_t *fake_i2c_rx_dma_data;
static uint16_t fake_i2c_dma_length;
static const uint8_t *fake_spi_tx_dma_data;
static uint8_t *fake_spi_rx_dma_data;
static uint16_t fake_spi_dma_length;
static uint32_t *fake_adc_dma_data;
static uint32_t fake_adc_dma_length;

static void fake_reset(void)
{
    fake_sync_receive_status = HAL_OK;
    fake_tick = 0u;
    fake_sync_tx_calls = 0u;
    fake_tx_dma_status = HAL_OK;
    fake_rx_dma_status = HAL_OK;
    fake_abort_tx_status = HAL_OK;
    fake_abort_rx_status = HAL_OK;
    fake_i2c_tx_dma_status = HAL_OK;
    fake_i2c_rx_dma_status = HAL_OK;
    fake_i2c_abort_status = HAL_OK;
    fake_spi_tx_dma_status = HAL_OK;
    fake_spi_rx_dma_status = HAL_OK;
    fake_spi_tx_rx_dma_status = HAL_OK;
    fake_spi_abort_status = HAL_OK;
    fake_adc_start_dma_status = HAL_OK;
    fake_adc_stop_dma_status = HAL_OK;
    fake_timer_stop_status = HAL_OK;
    fake_tx_dma_calls = 0u;
    fake_rx_dma_calls = 0u;
    fake_abort_tx_calls = 0u;
    fake_abort_rx_calls = 0u;
    fake_i2c_tx_dma_calls = 0u;
    fake_i2c_rx_dma_calls = 0u;
    fake_i2c_abort_calls = 0u;
    fake_spi_tx_dma_calls = 0u;
    fake_spi_rx_dma_calls = 0u;
    fake_spi_tx_rx_dma_calls = 0u;
    fake_spi_abort_calls = 0u;
    fake_adc_start_dma_calls = 0u;
    fake_adc_stop_dma_calls = 0u;
    fake_timer_start_calls = 0u;
    fake_timer_stop_calls = 0u;
    fake_tx_dma_data = 0;
    fake_rx_dma_data = 0;
    fake_tx_dma_length = 0u;
    fake_rx_dma_length = 0u;
    fake_i2c_dma_address = 0u;
    fake_i2c_tx_dma_data = 0;
    fake_i2c_rx_dma_data = 0;
    fake_i2c_dma_length = 0u;
    fake_spi_tx_dma_data = 0;
    fake_spi_rx_dma_data = 0;
    fake_spi_dma_length = 0u;
    fake_adc_dma_data = 0;
    fake_adc_dma_length = 0u;
}

uint8_t HAL_GPIO_ReadPin(GPIO_TypeDef *port, uint16_t pin)
{
    (void)port;
    (void)pin;
    return 0u;
}

void HAL_GPIO_WritePin(GPIO_TypeDef *port, uint16_t pin, uint32_t state)
{
    (void)port;
    (void)pin;
    (void)state;
}

void HAL_GPIO_TogglePin(GPIO_TypeDef *port, uint16_t pin)
{
    (void)port;
    (void)pin;
}

HAL_StatusTypeDef HAL_TIM_PWM_Start(TIM_HandleTypeDef *timer, uint32_t channel)
{
    (void)timer;
    (void)channel;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_TIM_PWM_Stop(TIM_HandleTypeDef *timer, uint32_t channel)
{
    (void)timer;
    (void)channel;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_TIM_Base_Start_IT(TIM_HandleTypeDef *timer)
{
    (void)timer;
    ++fake_timer_start_calls;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_TIM_Base_Stop_IT(TIM_HandleTypeDef *timer)
{
    (void)timer;
    ++fake_timer_stop_calls;
    return fake_timer_stop_status;
}

HAL_StatusTypeDef HAL_UART_Transmit(UART_HandleTypeDef *uart,
                                    uint8_t *data,
                                    uint16_t length,
                                    uint32_t timeout)
{
    (void)uart;
    (void)data;
    (void)length;
    (void)timeout;
    ++fake_sync_tx_calls;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_UART_Receive(UART_HandleTypeDef *uart,
                                   uint8_t *data,
                                   uint16_t length,
                                   uint32_t timeout)
{
    (void)uart;
    (void)data;
    (void)length;
    (void)timeout;
    return fake_sync_receive_status;
}

HAL_StatusTypeDef HAL_UART_Transmit_DMA(UART_HandleTypeDef *uart,
                                        const uint8_t *data,
                                        uint16_t length)
{
    (void)uart;
    ++fake_tx_dma_calls;
    fake_tx_dma_data = data;
    fake_tx_dma_length = length;
    return fake_tx_dma_status;
}

HAL_StatusTypeDef HAL_UART_Receive_DMA(UART_HandleTypeDef *uart,
                                       uint8_t *data,
                                       uint16_t length)
{
    (void)uart;
    ++fake_rx_dma_calls;
    fake_rx_dma_data = data;
    fake_rx_dma_length = length;
    return fake_rx_dma_status;
}

HAL_StatusTypeDef HAL_UART_AbortTransmit(UART_HandleTypeDef *uart)
{
    (void)uart;
    ++fake_abort_tx_calls;
    return fake_abort_tx_status;
}

HAL_StatusTypeDef HAL_UART_AbortReceive(UART_HandleTypeDef *uart)
{
    (void)uart;
    ++fake_abort_rx_calls;
    return fake_abort_rx_status;
}

HAL_StatusTypeDef HAL_I2C_Master_Transmit(I2C_HandleTypeDef *i2c,
                                          uint16_t address,
                                          uint8_t *data,
                                          uint16_t length,
                                          uint32_t timeout)
{
    (void)i2c;
    (void)address;
    (void)data;
    (void)length;
    (void)timeout;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_I2C_Master_Receive(I2C_HandleTypeDef *i2c,
                                          uint16_t address,
                                          uint8_t *data,
                                         uint16_t length,
                                         uint32_t timeout)
{
    (void)i2c;
    (void)address;
    (void)data;
    (void)length;
    (void)timeout;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_I2C_Master_Transmit_DMA(I2C_HandleTypeDef *i2c,
                                              uint16_t address,
                                              uint8_t *data,
                                              uint16_t length)
{
    (void)i2c;
    ++fake_i2c_tx_dma_calls;
    fake_i2c_dma_address = address;
    fake_i2c_tx_dma_data = data;
    fake_i2c_dma_length = length;
    return fake_i2c_tx_dma_status;
}

HAL_StatusTypeDef HAL_I2C_Master_Receive_DMA(I2C_HandleTypeDef *i2c,
                                             uint16_t address,
                                             uint8_t *data,
                                             uint16_t length)
{
    (void)i2c;
    ++fake_i2c_rx_dma_calls;
    fake_i2c_dma_address = address;
    fake_i2c_rx_dma_data = data;
    fake_i2c_dma_length = length;
    return fake_i2c_rx_dma_status;
}

HAL_StatusTypeDef HAL_I2C_Master_Abort_IT(I2C_HandleTypeDef *i2c,
                                          uint16_t address)
{
    (void)i2c;
    ++fake_i2c_abort_calls;
    fake_i2c_dma_address = address;
    return fake_i2c_abort_status;
}

HAL_StatusTypeDef HAL_SPI_TransmitReceive(SPI_HandleTypeDef *spi,
                                          uint8_t *tx,
                                          uint8_t *rx,
                                          uint16_t length,
                                          uint32_t timeout)
{
    (void)spi;
    (void)tx;
    (void)rx;
    (void)length;
    (void)timeout;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_SPI_Transmit_DMA(SPI_HandleTypeDef *spi,
                                       const uint8_t *data,
                                       uint16_t length)
{
    (void)spi;
    ++fake_spi_tx_dma_calls;
    fake_spi_tx_dma_data = data;
    fake_spi_dma_length = length;
    return fake_spi_tx_dma_status;
}

HAL_StatusTypeDef HAL_SPI_Receive_DMA(SPI_HandleTypeDef *spi,
                                      uint8_t *data,
                                      uint16_t length)
{
    (void)spi;
    ++fake_spi_rx_dma_calls;
    fake_spi_rx_dma_data = data;
    fake_spi_dma_length = length;
    return fake_spi_rx_dma_status;
}

HAL_StatusTypeDef HAL_SPI_TransmitReceive_DMA(SPI_HandleTypeDef *spi,
                                              const uint8_t *tx,
                                              uint8_t *rx,
                                              uint16_t length)
{
    (void)spi;
    ++fake_spi_tx_rx_dma_calls;
    fake_spi_tx_dma_data = tx;
    fake_spi_rx_dma_data = rx;
    fake_spi_dma_length = length;
    return fake_spi_tx_rx_dma_status;
}

HAL_StatusTypeDef HAL_SPI_Abort_IT(SPI_HandleTypeDef *spi)
{
    (void)spi;
    ++fake_spi_abort_calls;
    return fake_spi_abort_status;
}

HAL_StatusTypeDef HAL_ADC_Start_DMA(ADC_HandleTypeDef *adc,
                                    uint32_t *data,
                                    uint32_t length)
{
    (void)adc;
    ++fake_adc_start_dma_calls;
    fake_adc_dma_data = data;
    fake_adc_dma_length = length;
    return fake_adc_start_dma_status;
}

HAL_StatusTypeDef HAL_ADC_Stop_DMA(ADC_HandleTypeDef *adc)
{
    (void)adc;
    ++fake_adc_stop_dma_calls;
    return fake_adc_stop_dma_status;
}

HAL_StatusTypeDef HAL_ADC_Start(ADC_HandleTypeDef *adc)
{
    (void)adc;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_ADC_PollForConversion(ADC_HandleTypeDef *adc,
                                            uint32_t timeout)
{
    (void)adc;
    (void)timeout;
    return HAL_OK;
}

uint32_t HAL_ADC_GetValue(ADC_HandleTypeDef *adc)
{
    (void)adc;
    return 0u;
}

HAL_StatusTypeDef HAL_ADC_Stop(ADC_HandleTypeDef *adc)
{
    (void)adc;
    return HAL_OK;
}

uint32_t HAL_GetTick(void)
{
    return fake_tick;
}

void HAL_Delay(uint32_t milliseconds)
{
    (void)milliseconds;
}

static efw_hal_uart_t uart3;
static const efw_hal_async_ops_t uart3_async_ops = {
    efw_hal_uart_async_start,
    efw_hal_uart_async_cancel
};
static const efw_hal_ops_t uart3_ops = {
    .base = { "uart3", EFW_IO_KIND_HAL, &uart3 },
    EFW_HAL_UART,
    3u,
    0,
    0,
    0,
    0,
    &uart3_async_ops
};

static efw_hal_i2c_t i2c1;
static efw_hal_spi_t spi1;
static efw_hal_adc_t adc1;
static efw_hal_timer_t timer2;
static const efw_hal_async_ops_t i2c1_async_ops = {
    efw_hal_i2c_async_start,
    efw_hal_i2c_async_cancel
};
static const efw_hal_async_ops_t spi1_async_ops = {
    efw_hal_spi_async_start,
    efw_hal_spi_async_cancel
};
static const efw_hal_async_ops_t adc1_async_ops = {
    efw_hal_adc_async_start,
    efw_hal_adc_async_cancel
};
static const efw_hal_async_ops_t timer2_async_ops = {
    efw_hal_timer_async_start,
    efw_hal_timer_async_cancel
};
static const efw_hal_ops_t i2c1_ops = {
    .base = { "i2c1", EFW_IO_KIND_HAL, &i2c1 },
    EFW_HAL_I2C,
    1u,
    0,
    0,
    0,
    0,
    &i2c1_async_ops
};
static const efw_hal_ops_t spi1_ops = {
    .base = { "spi1", EFW_IO_KIND_HAL, &spi1 },
    EFW_HAL_SPI,
    1u,
    0,
    0,
    0,
    0,
    &spi1_async_ops
};
static const efw_hal_ops_t adc1_ops = {
    .base = { "adc1", EFW_IO_KIND_HAL, &adc1 },
    EFW_HAL_ADC,
    1u,
    0,
    0,
    0,
    0,
    &adc1_async_ops
};
static const efw_hal_ops_t timer2_ops = {
    .base = { "timer2", EFW_IO_KIND_HAL, &timer2 },
    EFW_HAL_TIMER,
    2u,
    0,
    0,
    0,
    0,
    &timer2_async_ops
};

int main(void)
{
    UART_HandleTypeDef fake_uart = { USART3, 0u, 0u };
    I2C_HandleTypeDef fake_i2c = { 0u };
    SPI_HandleTypeDef fake_spi = { 0u };
    ADC_HandleTypeDef fake_adc = { 0u };
    TIM_HandleTypeDef fake_timer = { 0u };
    efw_hal_async_request_t tx_request;
    efw_hal_async_request_t rx_request;
    efw_hal_async_request_t i2c_request;
    efw_hal_async_request_t spi_request;
    efw_hal_async_request_t adc_request;
    efw_hal_async_request_t timer_request;
    efw_hal_async_request_t secondary_request;
    efw_hal_i2c_async_options_t i2c_options = { 0x3cu };
    efw_hal_spi_async_buffers_t spi_buffers;
    uint8_t tx_buffer[4] = { 1u, 2u, 3u, 4u };
    uint8_t rx_buffer[4] = { 0u };
    uint8_t spi_tx_buffer[4] = { 5u, 6u, 7u, 8u };
    uint8_t spi_rx_buffer[4] = { 0u };
    uint32_t adc_samples[2] = { 0u, 0u };
    uint16_t actual;

    fake_reset();

    /* GPIO name parsing must reject truncated/out-of-range/malformed names
     * instead of reading past the string or shifting by >= 32. */
    {
        efw_hal_gpio_t gpio;
        const efw_hal_resource_ref_t button = {"USER_BUTTON", "PA0"};
        const efw_hal_resource_ref_t invalid = {"USER_BUTTON", "PX0"};
        memset(&gpio, 0, sizeof(gpio));
        CHECK(efw_hal_gpio_init(&gpio, "PA0") == EFW_OK);
        CHECK(gpio.port == GPIOA && gpio.pin == 1u);
        CHECK(efw_hal_gpio_bind(&gpio, &button) == EFW_OK);
        CHECK(gpio.resource_id == button.id);
        CHECK(efw_hal_gpio_bind(&gpio, &invalid) == EFW_ERR_INVALID);
        CHECK(efw_hal_gpio_init(&gpio, "PB13") == EFW_OK);
        CHECK(gpio.port == GPIOB && gpio.pin == (uint16_t)(1u << 13));
        CHECK(efw_hal_gpio_init(&gpio, "P") == EFW_ERR_INVALID);
        CHECK(efw_hal_gpio_init(&gpio, "PA") == EFW_ERR_INVALID);
        CHECK(efw_hal_gpio_init(&gpio, "PA16") == EFW_ERR_INVALID);
        CHECK(efw_hal_gpio_init(&gpio, "PA99") == EFW_ERR_INVALID);
        CHECK(efw_hal_gpio_init(&gpio, "PA0x") == EFW_ERR_INVALID);
        CHECK(efw_hal_gpio_init(&gpio, "PX0") == EFW_ERR_INVALID);
        CHECK(efw_hal_gpio_init(&gpio, "P13") == EFW_ERR_INVALID);
    }

    uart3.huart = &fake_uart;
    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_hal_uart_init(&uart3, "uart3", 115200u) == EFW_OK);
    uart3.huart = &fake_uart;
    CHECK(efw_hal_register(&uart3_ops) == EFW_OK);
    CHECK(efw_hal_i2c_init(&i2c1, "i2c1", 400000u) == EFW_OK);
    i2c1.hi2c = &fake_i2c;
    CHECK(efw_hal_register(&i2c1_ops) == EFW_OK);
    CHECK(efw_hal_spi_init(&spi1, "spi1", 8000000u) == EFW_OK);
    spi1.hspi = &fake_spi;
    CHECK(efw_hal_register(&spi1_ops) == EFW_OK);
    CHECK(efw_hal_adc_init(&adc1, "adc1") == EFW_OK);
    adc1.hadc = &fake_adc;
    CHECK(efw_hal_register(&adc1_ops) == EFW_OK);
    CHECK(efw_hal_timer_init(&timer2, "timer2", 1000u) == EFW_OK);
    timer2.htim = &fake_timer;
    CHECK(efw_hal_register(&timer2_ops) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);

    fake_uart.RxXferSize = 5u;
    fake_uart.RxXferCount = 2u;
    CHECK(efw_hal_uart_send(&uart3, 0, 0u) == EFW_OK);
    CHECK(fake_sync_tx_calls == 0u);
    fake_sync_receive_status = HAL_TIMEOUT;
    actual = 0u;
    CHECK(efw_hal_uart_receive(&uart3, rx_buffer, 5u, &actual) == EFW_OK);
    CHECK(actual == 3u);

    fake_tick = 123u;
    efw_fake_systick.LOAD = 71999u;
    efw_fake_systick.VAL = 36000u;
    CHECK(efw_hal_get_time_us() == 123499u);
    efw_fake_systick.VAL = 72000u;
    CHECK(efw_hal_get_time_us() == 123000u);

    CHECK(efw_hal_async_request_init(&tx_request, EFW_HAL_ASYNC_WRITE,
                                     tx_buffer, sizeof(tx_buffer), 1u) == EFW_OK);
    CHECK(efw_hal_async_request_init(&rx_request, EFW_HAL_ASYNC_READ,
                                     rx_buffer, sizeof(rx_buffer), 2u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &tx_request) == EFW_OK);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_PENDING);
    CHECK(fake_tx_dma_calls == 1u);
    CHECK(fake_tx_dma_data == tx_buffer);
    CHECK(fake_tx_dma_length == sizeof(tx_buffer));
    CHECK(efw_hal_async_start("uart3", &rx_request) == EFW_ERR_BUSY);
    CHECK(efw_hal_async_get_state(&rx_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&rx_request) == EFW_ERR_BUSY);

    efw_hal_uart_dma_tx_complete(&uart3);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_COMPLETE);
    CHECK(efw_hal_async_get_actual(&tx_request) == sizeof(tx_buffer));

    CHECK(efw_hal_async_start("uart3", &rx_request) == EFW_OK);
    CHECK(fake_rx_dma_calls == 1u);
    efw_hal_uart_dma_rx_complete(&uart3);
    CHECK(efw_hal_async_get_state(&rx_request) == EFW_HAL_ASYNC_COMPLETE);

    CHECK(efw_hal_async_request_init(&rx_request, EFW_HAL_ASYNC_READ,
                                     rx_buffer, sizeof(rx_buffer), 3u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &rx_request) == EFW_OK);
    CHECK(fake_rx_dma_calls == 2u);
    CHECK(fake_rx_dma_data == rx_buffer);
    CHECK(fake_rx_dma_length == sizeof(rx_buffer));
    efw_hal_uart_dma_rx_complete(&uart3);
    CHECK(efw_hal_async_get_state(&rx_request) == EFW_HAL_ASYNC_COMPLETE);
    CHECK(efw_hal_async_get_actual(&rx_request) == sizeof(rx_buffer));

    CHECK(efw_hal_async_request_init(&tx_request, EFW_HAL_ASYNC_WRITE,
                                     tx_buffer, sizeof(tx_buffer), 4u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &tx_request) == EFW_OK);
    efw_hal_uart_dma_error(&uart3);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&tx_request) == EFW_ERR_IO);

    CHECK(efw_hal_async_request_init(&rx_request, EFW_HAL_ASYNC_READ,
                                     rx_buffer, sizeof(rx_buffer), 5u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &rx_request) == EFW_OK);
    CHECK(efw_hal_async_cancel("uart3", &rx_request) == EFW_OK);
    CHECK(fake_abort_rx_calls == 1u);
    CHECK(efw_hal_async_get_state(&rx_request) == EFW_HAL_ASYNC_CANCELED);

    CHECK(efw_hal_async_request_init(&tx_request, EFW_HAL_ASYNC_WRITE,
                                     tx_buffer, sizeof(tx_buffer), 24u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &tx_request) == EFW_OK);
    fake_abort_tx_status = HAL_ERROR;
    CHECK(efw_hal_async_cancel("uart3", &tx_request) == EFW_ERR_IO);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_PENDING);
    CHECK(uart3.async_request == &tx_request);
    fake_abort_tx_status = HAL_OK;
    CHECK(efw_hal_async_cancel("uart3", &tx_request) == EFW_OK);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_CANCELED);

    CHECK(efw_hal_async_request_init(&tx_request, EFW_HAL_ASYNC_WRITE,
                                     tx_buffer, sizeof(tx_buffer), 6u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &tx_request) == EFW_OK);
    CHECK(efw_hal_async_cancel("uart3", &tx_request) == EFW_OK);
    CHECK(fake_abort_tx_calls == 3u);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_CANCELED);

    fake_tx_dma_status = HAL_BUSY;
    CHECK(efw_hal_async_request_init(&tx_request, EFW_HAL_ASYNC_WRITE,
                                     tx_buffer, sizeof(tx_buffer), 7u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &tx_request) == EFW_ERR_BUSY);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&tx_request) == EFW_ERR_BUSY);
    CHECK(uart3.async_request == 0);

    CHECK(efw_hal_async_request_init(&tx_request, EFW_HAL_ASYNC_WRITE,
                                     0, 0u, 8u) == EFW_OK);
    CHECK(efw_hal_async_start("uart3", &tx_request) == EFW_OK);
    CHECK(efw_hal_async_get_state(&tx_request) == EFW_HAL_ASYNC_COMPLETE);
    CHECK(efw_hal_async_get_actual(&tx_request) == 0u);

    CHECK(efw_hal_async_request_init(&i2c_request, EFW_HAL_ASYNC_WRITE,
                                     tx_buffer, sizeof(tx_buffer), 9u) == EFW_OK);
    CHECK(efw_hal_async_request_set_context(&i2c_request, &i2c_options) ==
          EFW_OK);
    CHECK(efw_hal_async_request_get_context(&i2c_request) == &i2c_options);
    CHECK(efw_hal_async_start("i2c1", &i2c_request) == EFW_OK);
    CHECK(fake_i2c_tx_dma_calls == 1u);
    CHECK(fake_i2c_dma_address == (uint16_t)(0x3cu << 1));
    CHECK(fake_i2c_tx_dma_data == tx_buffer);
    CHECK(fake_i2c_dma_length == sizeof(tx_buffer));
    CHECK(efw_hal_async_request_set_context(&i2c_request, 0) == EFW_ERR_BUSY);
    CHECK(efw_hal_async_request_init(&secondary_request, EFW_HAL_ASYNC_READ,
                                     rx_buffer, sizeof(rx_buffer), 20u) == EFW_OK);
    CHECK(efw_hal_async_request_set_context(&secondary_request, &i2c_options) ==
          EFW_OK);
    CHECK(efw_hal_async_start("i2c1", &secondary_request) == EFW_ERR_BUSY);
    CHECK(efw_hal_async_get_state(&secondary_request) == EFW_HAL_ASYNC_ERROR);
    efw_hal_i2c_dma_tx_complete(&i2c1);
    CHECK(efw_hal_async_get_state(&i2c_request) == EFW_HAL_ASYNC_COMPLETE);
    CHECK(efw_hal_async_get_actual(&i2c_request) == sizeof(tx_buffer));

    CHECK(efw_hal_async_request_init(&i2c_request, EFW_HAL_ASYNC_READ,
                                     rx_buffer, sizeof(rx_buffer), 10u) == EFW_OK);
    CHECK(efw_hal_async_request_set_context(&i2c_request, &i2c_options) ==
          EFW_OK);
    CHECK(efw_hal_async_start_handle(0u, &i2c_request) ==
          EFW_ERR_INVALID_HANDLE);

    CHECK(efw_hal_async_start("i2c1", &i2c_request) == EFW_OK);
    CHECK(fake_i2c_rx_dma_calls == 1u);
    efw_hal_i2c_dma_error(&i2c1);
    CHECK(efw_hal_async_get_state(&i2c_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&i2c_request) == EFW_ERR_IO);

    CHECK(efw_hal_async_request_init(&i2c_request, EFW_HAL_ASYNC_WRITE,
                                     tx_buffer, sizeof(tx_buffer), 11u) == EFW_OK);
    CHECK(efw_hal_async_request_set_context(&i2c_request, &i2c_options) ==
          EFW_OK);
    CHECK(efw_hal_async_start("i2c1", &i2c_request) == EFW_OK);
    CHECK(efw_hal_async_cancel("i2c1", &i2c_request) == EFW_OK);
    CHECK(fake_i2c_abort_calls == 1u);
    CHECK(efw_hal_async_get_state(&i2c_request) == EFW_HAL_ASYNC_CANCELED);

    spi_buffers.tx_buffer = spi_tx_buffer;
    spi_buffers.rx_buffer = spi_rx_buffer;
    CHECK(efw_hal_async_request_init(&spi_request, EFW_HAL_ASYNC_READ,
                                     spi_rx_buffer, sizeof(spi_rx_buffer), 12u) ==
          EFW_OK);
    CHECK(efw_hal_async_request_set_context(&spi_request, &spi_buffers) ==
          EFW_OK);
    CHECK(efw_hal_async_start("spi1", &spi_request) == EFW_OK);
    CHECK(fake_spi_tx_rx_dma_calls == 1u);
    CHECK(fake_spi_tx_dma_data == spi_tx_buffer);
    CHECK(fake_spi_rx_dma_data == spi_rx_buffer);
    CHECK(fake_spi_dma_length == sizeof(spi_rx_buffer));
    efw_hal_spi_dma_complete(&spi1);
    CHECK(efw_hal_async_get_state(&spi_request) == EFW_HAL_ASYNC_COMPLETE);

    CHECK(efw_hal_async_request_init(&spi_request, EFW_HAL_ASYNC_WRITE,
                                     spi_tx_buffer, sizeof(spi_tx_buffer), 13u) ==
          EFW_OK);
    CHECK(efw_hal_async_start("spi1", &spi_request) == EFW_OK);
    CHECK(fake_spi_tx_dma_calls == 1u);
    CHECK(fake_spi_tx_dma_data == spi_tx_buffer);
    CHECK(efw_hal_async_cancel("spi1", &spi_request) == EFW_OK);
    CHECK(fake_spi_abort_calls == 1u);
    CHECK(efw_hal_async_get_state(&spi_request) == EFW_HAL_ASYNC_CANCELED);

    CHECK(efw_hal_async_request_init(&adc_request, EFW_HAL_ASYNC_READ,
                                     adc_samples, sizeof(adc_samples), 14u) ==
          EFW_OK);
    CHECK(efw_hal_async_start("adc1", &adc_request) == EFW_OK);
    CHECK(fake_adc_start_dma_calls == 1u);
    CHECK(fake_adc_dma_data == adc_samples);
    CHECK(fake_adc_dma_length == 2u);
    efw_hal_adc_dma_complete(&adc1);
    CHECK(efw_hal_async_get_state(&adc_request) == EFW_HAL_ASYNC_COMPLETE);
    CHECK(efw_hal_async_get_actual(&adc_request) == sizeof(adc_samples));

    CHECK(efw_hal_async_request_init(&adc_request, EFW_HAL_ASYNC_READ,
                                     rx_buffer, 3u, 15u) == EFW_OK);
    CHECK(efw_hal_async_start("adc1", &adc_request) == EFW_ERR_RANGE);
    CHECK(efw_hal_async_get_state(&adc_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&adc_request) == EFW_ERR_RANGE);

    CHECK(efw_hal_async_request_init(&adc_request, EFW_HAL_ASYNC_READ,
                                     adc_samples, sizeof(adc_samples), 16u) ==
          EFW_OK);
    CHECK(efw_hal_async_start("adc1", &adc_request) == EFW_OK);
    CHECK(efw_hal_async_cancel("adc1", &adc_request) == EFW_OK);
    CHECK(fake_adc_stop_dma_calls == 1u);
    CHECK(efw_hal_async_get_state(&adc_request) == EFW_HAL_ASYNC_CANCELED);

    CHECK(efw_hal_async_request_init(&adc_request, EFW_HAL_ASYNC_READ,
                                     adc_samples, sizeof(adc_samples), 17u) ==
          EFW_OK);
    CHECK(efw_hal_async_start("adc1", &adc_request) == EFW_OK);
    efw_hal_adc_dma_error(&adc1);
    CHECK(efw_hal_async_get_state(&adc_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&adc_request) == EFW_ERR_IO);

    CHECK(efw_hal_async_request_init(&adc_request, EFW_HAL_ASYNC_READ,
                                     adc_samples, sizeof(adc_samples), 18u) ==
          EFW_OK);
    CHECK(efw_hal_async_start("adc1", &adc_request) == EFW_OK);
    fake_adc_stop_dma_status = HAL_ERROR;
    CHECK(efw_hal_async_cancel("adc1", &adc_request) == EFW_ERR_IO);
    CHECK(efw_hal_async_get_state(&adc_request) == EFW_HAL_ASYNC_PENDING);
    fake_adc_stop_dma_status = HAL_OK;
    CHECK(efw_hal_async_cancel("adc1", &adc_request) == EFW_OK);
    CHECK(efw_hal_async_get_state(&adc_request) == EFW_HAL_ASYNC_CANCELED);

    CHECK(efw_hal_async_request_init(&timer_request, EFW_HAL_ASYNC_READ,
                                     0, 0u, 19u) == EFW_OK);
    CHECK(efw_hal_async_start("timer2", &timer_request) == EFW_OK);
    CHECK(fake_timer_start_calls == 1u);
    CHECK(efw_hal_async_request_init(&secondary_request, EFW_HAL_ASYNC_READ,
                                     0, 0u, 20u) == EFW_OK);
    CHECK(efw_hal_async_start("timer2", &secondary_request) == EFW_ERR_BUSY);
    efw_hal_timer_async_complete(&timer2);
    CHECK(fake_timer_stop_calls == 1u);
    CHECK(efw_hal_async_get_state(&timer_request) == EFW_HAL_ASYNC_COMPLETE);

    CHECK(efw_hal_async_request_init(&timer_request, EFW_HAL_ASYNC_READ,
                                     0, 0u, 21u) == EFW_OK);
    CHECK(efw_hal_async_start("timer2", &timer_request) == EFW_OK);
    efw_hal_timer_async_error(&timer2);
    CHECK(efw_hal_async_get_state(&timer_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&timer_request) == EFW_ERR_IO);

    CHECK(efw_hal_async_request_init(&timer_request, EFW_HAL_ASYNC_READ,
                                     0, 0u, 22u) == EFW_OK);
    CHECK(efw_hal_async_start("timer2", &timer_request) == EFW_OK);
    fake_timer_stop_status = HAL_ERROR;
    efw_hal_timer_async_error(&timer2);
    CHECK(efw_hal_async_get_state(&timer_request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&timer_request) == EFW_ERR_IO);
    fake_timer_stop_status = HAL_OK;

    CHECK(efw_hal_async_request_init(&timer_request, EFW_HAL_ASYNC_READ,
                                     0, 0u, 23u) == EFW_OK);
    CHECK(efw_hal_async_start("timer2", &timer_request) == EFW_OK);
    fake_timer_stop_status = HAL_ERROR;
    CHECK(efw_hal_async_cancel("timer2", &timer_request) == EFW_ERR_IO);
    CHECK(efw_hal_async_get_state(&timer_request) == EFW_HAL_ASYNC_PENDING);
    fake_timer_stop_status = HAL_OK;
    CHECK(efw_hal_async_cancel("timer2", &timer_request) == EFW_OK);
    CHECK(efw_hal_async_get_state(&timer_request) == EFW_HAL_ASYNC_CANCELED);

    return 0;
}
