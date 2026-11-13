#ifndef EFW_STM32_HAL_FAKE_H
#define EFW_STM32_HAL_FAKE_H

#include <stdint.h>

#define HAL_ADC_MODULE_ENABLED
#define HAL_I2C_MODULE_ENABLED
#define HAL_SPI_MODULE_ENABLED
#define HAL_TIM_MODULE_ENABLED

typedef enum {
    HAL_OK = 0,
    HAL_ERROR,
    HAL_BUSY,
    HAL_TIMEOUT
} HAL_StatusTypeDef;

typedef struct {
    uint32_t value;
} GPIO_TypeDef;

typedef struct {
    uint32_t value;
} TIM_HandleTypeDef;

typedef struct {
    uint32_t value;
} USART_TypeDef;

typedef struct {
    USART_TypeDef *Instance;
    uint16_t RxXferSize;
    uint16_t RxXferCount;
} UART_HandleTypeDef;

typedef struct {
    uint32_t value;
} I2C_HandleTypeDef;

typedef struct {
    uint32_t value;
} SPI_HandleTypeDef;

typedef struct {
    uint32_t value;
} ADC_HandleTypeDef;

typedef struct {
    uint32_t LOAD;
    uint32_t VAL;
} SysTick_Type;

extern GPIO_TypeDef efw_fake_gpioa;
extern GPIO_TypeDef efw_fake_gpiob;
extern GPIO_TypeDef efw_fake_gpioc;
extern GPIO_TypeDef efw_fake_gpiod;
extern GPIO_TypeDef efw_fake_gpioe;
extern USART_TypeDef efw_fake_usart3;
extern SysTick_Type efw_fake_systick;
extern uint32_t SystemCoreClock;

#define GPIOA (&efw_fake_gpioa)
#define GPIOB (&efw_fake_gpiob)
#define GPIOC (&efw_fake_gpioc)
#define GPIOD (&efw_fake_gpiod)
#define GPIOE (&efw_fake_gpioe)
#define USART3 (&efw_fake_usart3)
#define SysTick (&efw_fake_systick)

#define GPIO_PIN_SET 1U
#define GPIO_PIN_RESET 0U

#define __HAL_RCC_GPIOA_CLK_ENABLE() ((void)0)
#define __HAL_RCC_GPIOB_CLK_ENABLE() ((void)0)
#define __HAL_RCC_GPIOC_CLK_ENABLE() ((void)0)
#define __HAL_RCC_GPIOD_CLK_ENABLE() ((void)0)
#define __HAL_RCC_GPIOE_CLK_ENABLE() ((void)0)

#define __HAL_TIM_GET_AUTORELOAD(handle) ((void)(handle), 0U)
#define __HAL_TIM_SET_COMPARE(handle, channel, pulse) \
    ((void)(handle), (void)(channel), (void)(pulse))

uint8_t HAL_GPIO_ReadPin(GPIO_TypeDef *port, uint16_t pin);
void HAL_GPIO_WritePin(GPIO_TypeDef *port, uint16_t pin, uint32_t state);
void HAL_GPIO_TogglePin(GPIO_TypeDef *port, uint16_t pin);

HAL_StatusTypeDef HAL_TIM_PWM_Start(TIM_HandleTypeDef *timer, uint32_t channel);
HAL_StatusTypeDef HAL_TIM_PWM_Stop(TIM_HandleTypeDef *timer, uint32_t channel);
HAL_StatusTypeDef HAL_TIM_Base_Start_IT(TIM_HandleTypeDef *timer);
HAL_StatusTypeDef HAL_TIM_Base_Stop_IT(TIM_HandleTypeDef *timer);

HAL_StatusTypeDef HAL_UART_Transmit(UART_HandleTypeDef *uart,
                                    uint8_t *data,
                                    uint16_t length,
                                    uint32_t timeout);
HAL_StatusTypeDef HAL_UART_Receive(UART_HandleTypeDef *uart,
                                   uint8_t *data,
                                   uint16_t length,
                                   uint32_t timeout);
HAL_StatusTypeDef HAL_UART_Transmit_DMA(UART_HandleTypeDef *uart,
                                        const uint8_t *data,
                                        uint16_t length);
HAL_StatusTypeDef HAL_UART_Receive_DMA(UART_HandleTypeDef *uart,
                                       uint8_t *data,
                                       uint16_t length);
HAL_StatusTypeDef HAL_UART_AbortTransmit(UART_HandleTypeDef *uart);
HAL_StatusTypeDef HAL_UART_AbortReceive(UART_HandleTypeDef *uart);

HAL_StatusTypeDef HAL_I2C_Master_Transmit(I2C_HandleTypeDef *i2c,
                                          uint16_t address,
                                          uint8_t *data,
                                          uint16_t length,
                                          uint32_t timeout);
HAL_StatusTypeDef HAL_I2C_Master_Receive(I2C_HandleTypeDef *i2c,
                                          uint16_t address,
                                          uint8_t *data,
                                          uint16_t length,
                                          uint32_t timeout);
HAL_StatusTypeDef HAL_I2C_Master_Transmit_DMA(I2C_HandleTypeDef *i2c,
                                              uint16_t address,
                                              uint8_t *data,
                                              uint16_t length);
HAL_StatusTypeDef HAL_I2C_Master_Receive_DMA(I2C_HandleTypeDef *i2c,
                                             uint16_t address,
                                             uint8_t *data,
                                             uint16_t length);
HAL_StatusTypeDef HAL_I2C_Master_Abort_IT(I2C_HandleTypeDef *i2c,
                                          uint16_t address);

HAL_StatusTypeDef HAL_SPI_TransmitReceive(SPI_HandleTypeDef *spi,
                                          uint8_t *tx,
                                          uint8_t *rx,
                                          uint16_t length,
                                          uint32_t timeout);
HAL_StatusTypeDef HAL_SPI_Transmit_DMA(SPI_HandleTypeDef *spi,
                                       const uint8_t *data,
                                       uint16_t length);
HAL_StatusTypeDef HAL_SPI_Receive_DMA(SPI_HandleTypeDef *spi,
                                      uint8_t *data,
                                      uint16_t length);
HAL_StatusTypeDef HAL_SPI_TransmitReceive_DMA(SPI_HandleTypeDef *spi,
                                              const uint8_t *tx,
                                              uint8_t *rx,
                                              uint16_t length);
HAL_StatusTypeDef HAL_SPI_Abort_IT(SPI_HandleTypeDef *spi);

HAL_StatusTypeDef HAL_ADC_Start_DMA(ADC_HandleTypeDef *adc,
                                    uint32_t *data,
                                    uint32_t length);
HAL_StatusTypeDef HAL_ADC_Stop_DMA(ADC_HandleTypeDef *adc);
HAL_StatusTypeDef HAL_ADC_Start(ADC_HandleTypeDef *adc);
HAL_StatusTypeDef HAL_ADC_PollForConversion(ADC_HandleTypeDef *adc,
                                            uint32_t timeout);
uint32_t HAL_ADC_GetValue(ADC_HandleTypeDef *adc);
HAL_StatusTypeDef HAL_ADC_Stop(ADC_HandleTypeDef *adc);

uint32_t HAL_GetTick(void);
void HAL_Delay(uint32_t milliseconds);

#endif
