#include "app_config.h"
#include "main.h"
#include "telemetry.h"
#include "usart.h"

#if VOFA_ENABLE
#include "efw_stm32_bsp.h"
#define VOFA_RX_RING_SIZE 64U
#define VOFA_COMMAND_SIZE 32U
#define VOFA_TX_BUFFER_SIZE 128U
#define VOFA_ISR_RX_OVERFLOW 0x01U
#define VOFA_ISR_UART_ERROR 0x02U

static uint8_t vofa_rx_byte;
static volatile uint8_t vofa_rx_ring[VOFA_RX_RING_SIZE];
static volatile uint8_t vofa_rx_head;
static volatile uint8_t vofa_rx_tail;
static uint8_t vofa_tx_buffer[VOFA_TX_BUFFER_SIZE];
static volatile uint8_t vofa_tx_busy;
static volatile uint8_t vofa_isr_flags;
static char vofa_command[VOFA_COMMAND_SIZE];
static uint8_t vofa_command_length;
static uint8_t vofa_command_overflow;

static uint16_t VofaAppendText(char *buffer, uint16_t position, uint16_t capacity, const char *text)
{
  while ((*text != '\0') && (position < capacity)) buffer[position++] = *text++;
  return position;
}

static uint8_t VofaTextEqual(const char *left, const char *right)
{
  while ((*left != '\0') && (*right != '\0')) {
    if (*left++ != *right++) return 0U;
  }
  return ((*left == '\0') && (*right == '\0')) ? 1U : 0U;
}

static const char *VofaValueAfterPrefix(const char *command, const char *prefix)
{
  while (*prefix != '\0') {
    if (*command++ != *prefix++) return 0;
  }
  return command;
}

static uint8_t VofaParseUnsigned(const char *text, int32_t maximum, int32_t *value)
{
  int32_t result = 0;
  uint8_t has_digit = 0U;

  while ((*text == ' ') || (*text == '\t')) ++text;
  while ((*text >= '0') && (*text <= '9')) {
    has_digit = 1U;
    result = result * 10 + (*text - '0');
    if (result > maximum) return 0U;
    ++text;
  }
  while ((*text == ' ') || (*text == '\t')) ++text;
  if ((has_digit == 0U) || (*text != '\0')) return 0U;
  *value = result;
  return 1U;
}

static void ApplyVofaCommand(RobotContext *context, char *command)
{
  int32_t value;
  const char *number;

  if (VofaTextEqual(command, "GET") != 0U) {
    context->vofa_command_status = 6;
  } else if ((number = VofaValueAfterPrefix(command, "BASE=")) != 0) {
    if (VofaParseUnsigned(number, 3000, &value) == 0U) {
      context->vofa_command_status = -1;
      return;
    }
    context->police_base_cps_runtime = value;
    context->thief_base_cps_runtime = value;
    context->vofa_command_status = 1;
  } else if (((number = VofaValueAfterPrefix(command, "DIFF=")) != 0) ||
             ((number = VofaValueAfterPrefix(command, "DIF=")) != 0)) {
    if (VofaParseUnsigned(number, 500, &value) == 0U) {
      context->vofa_command_status = -1;
      return;
    }
    context->line_diff_per_level_runtime = value;
    context->vofa_command_status = 2;
  } else if ((number = VofaValueAfterPrefix(command, "MAX=")) != 0) {
    if (VofaParseUnsigned(number, 2000, &value) == 0U) {
      context->vofa_command_status = -1;
      return;
    }
    context->line_diff_max_runtime = value;
    context->vofa_command_status = 3;
  } else if ((number = VofaValueAfterPrefix(command, "MIN=")) != 0) {
    if ((VofaParseUnsigned(number, 2000, &value) == 0U) ||
        (value > context->target_cps_max_runtime)) {
      context->vofa_command_status = -1;
      return;
    }
    context->target_cps_min_runtime = value;
    context->vofa_command_status = 4;
  } else if ((number = VofaValueAfterPrefix(command, "LIMIT=")) != 0) {
    if ((VofaParseUnsigned(number, 3000, &value) == 0U) ||
        (value < context->target_cps_min_runtime)) {
      context->vofa_command_status = -1;
      return;
    }
    context->target_cps_max_runtime = value;
    context->vofa_command_status = 5;
  } else {
    context->vofa_command_status = -1;
  }
}

static void ProcessVofaCommands(RobotContext *context)
{
  uint8_t isr_flags;

  __disable_irq();
  isr_flags = vofa_isr_flags;
  vofa_isr_flags = 0U;
  __enable_irq();

  if ((isr_flags & VOFA_ISR_RX_OVERFLOW) != 0U) context->vofa_command_status = -3;
  if ((isr_flags & VOFA_ISR_UART_ERROR) != 0U) context->vofa_command_status = -4;

  while (vofa_rx_tail != vofa_rx_head) {
    char character = (char)vofa_rx_ring[vofa_rx_tail];
    vofa_rx_tail = (uint8_t)((vofa_rx_tail + 1U) % VOFA_RX_RING_SIZE);

    if ((character == '\r') || (character == '\n')) {
      if ((vofa_command_length > 0U) && (vofa_command_overflow == 0U)) {
        vofa_command[vofa_command_length] = '\0';
        ApplyVofaCommand(context, vofa_command);
      }
      vofa_command_length = 0U;
      vofa_command_overflow = 0U;
    } else if (vofa_command_overflow == 0U) {
      if ((character >= 'a') && (character <= 'z')) character -= ('a' - 'A');
      if (vofa_command_length < (VOFA_COMMAND_SIZE - 1U)) {
        vofa_command[vofa_command_length++] = character;
      } else {
        vofa_command_overflow = 1U;
        context->vofa_command_status = -2;
      }
    }
  }
}

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
  if (huart == &huart3) {
    uint8_t next;
    /* EFW DMA owns the callback while active; otherwise telemetry keeps IT RX. */
    if (efw_stm32_bsp_uart3_dma_rx_pending() != 0U) {
      efw_stm32_bsp_uart3_dma_rx_complete();
      return;
    }
    next = (uint8_t)((vofa_rx_head + 1U) % VOFA_RX_RING_SIZE);
    if (next != vofa_rx_tail) {
      vofa_rx_ring[vofa_rx_head] = vofa_rx_byte;
      vofa_rx_head = next;
      } else {
        vofa_isr_flags |= VOFA_ISR_RX_OVERFLOW;
      }
    (void)HAL_UART_Receive_IT(&huart3, &vofa_rx_byte, 1U);
  }
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
  if (huart == &huart3) {
    if ((efw_stm32_bsp_uart3_dma_rx_pending() != 0U) ||
        (efw_stm32_bsp_uart3_dma_tx_pending() != 0U)) {
      efw_stm32_bsp_uart3_dma_error();
      return;
    }
    vofa_isr_flags |= VOFA_ISR_UART_ERROR;
    (void)HAL_UART_Receive_IT(&huart3, &vofa_rx_byte, 1U);
  }
}

void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart)
{
  if (huart == &huart3) {
    if (efw_stm32_bsp_uart3_dma_tx_pending() != 0U) {
      efw_stm32_bsp_uart3_dma_tx_complete();
      return;
    }
    vofa_tx_busy = 0U;
  }
}

static uint16_t VofaAppendInt(char *buffer, uint16_t position, uint16_t capacity, int32_t value)
{
  char reversed[11];
  uint8_t count = 0U;
  uint32_t magnitude;

  if (value < 0) {
    if (position < capacity) buffer[position++] = '-';
    magnitude = (uint32_t)(-value);
  } else {
    magnitude = (uint32_t)value;
  }

  do {
    reversed[count++] = (char)('0' + (magnitude % 10U));
    magnitude /= 10U;
  } while ((magnitude != 0U) && (count < sizeof(reversed)));

  while ((count > 0U) && (position < capacity)) buffer[position++] = reversed[--count];
  return position;
}

static void VofaSend(const RobotContext *context)
{
  uint16_t length = 0U;
  char *tx = (char *)vofa_tx_buffer;
  const uint16_t capacity = (uint16_t)sizeof(vofa_tx_buffer);

  /* Telemetry is lossy by design; never block the control loop on a slow host. */
  if (vofa_tx_busy != 0U) return;

#if VOFA_OUTPUT_MODE == VOFA_MODE_LINE_RAW
  length = VofaAppendInt(tx, length, capacity, HAL_GPIO_ReadPin(L3_GPIO_Port, L3_Pin));
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, HAL_GPIO_ReadPin(L2_GPIO_Port, L2_Pin));
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, HAL_GPIO_ReadPin(L1_GPIO_Port, L1_Pin));
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, HAL_GPIO_ReadPin(R1_GPIO_Port, R1_Pin));
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, HAL_GPIO_ReadPin(R2_GPIO_Port, R2_Pin));
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, HAL_GPIO_ReadPin(R3_GPIO_Port, R3_Pin));
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity,
                        (context->role == ROLE_POLICE) ? context->police_base_cps_runtime : context->thief_base_cps_runtime);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->line_diff_per_level_runtime);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->line_diff_max_runtime);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->target_cps_min_runtime);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->target_cps_max_runtime);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->current_line_error);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->left_target_cps);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->right_target_cps);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->vofa_command_status);
#else
  length = VofaAppendInt(tx, length, capacity, context->left_speed_cps);
  length = VofaAppendText(tx, length, capacity, ",");
  length = VofaAppendInt(tx, length, capacity, context->right_speed_cps);
#endif
  length = VofaAppendText(tx, length, capacity, "\r\n");
  vofa_tx_busy = 1U;
  if (HAL_UART_Transmit_IT(&huart3, vofa_tx_buffer, length) != HAL_OK) vofa_tx_busy = 0U;
}

void Telemetry_Init(RobotContext *context)
{
  (void)context;
  vofa_rx_head = 0U;
  vofa_rx_tail = 0U;
  vofa_tx_busy = 0U;
  vofa_isr_flags = 0U;
  vofa_command_length = 0U;
  vofa_command_overflow = 0U;
  HAL_NVIC_SetPriority(USART3_IRQn, 1U, 0U);
  HAL_NVIC_EnableIRQ(USART3_IRQn);
  (void)HAL_UART_Receive_IT(&huart3, &vofa_rx_byte, 1U);
}

/* @efw.function type=system.action label="遥测初始化" */
void Telemetry_EfwInit(void)
{
  Telemetry_Init(RobotContext_Global());
}

void Telemetry_Process(RobotContext *context)
{
  ProcessVofaCommands(context);
}

/* @efw.function type=telemetry.command label="串口命令处理" */
void Telemetry_EfwProcess(void)
{
  Telemetry_Process(RobotContext_Global());
}

void Telemetry_Update(const RobotContext *context)
{
  VofaSend(context);
}

/* @efw.function type=telemetry.publish label="VOFA 输出" */
void Telemetry_EfwUpdate(void)
{
  Telemetry_Update(RobotContext_Global());
}

#else

void Telemetry_Init(RobotContext *context)
{
  (void)context;
}

void Telemetry_EfwInit(void)
{
  Telemetry_Init(RobotContext_Global());
}

void Telemetry_Process(RobotContext *context)
{
  (void)context;
}

void Telemetry_EfwProcess(void)
{
  Telemetry_Process(RobotContext_Global());
}

void Telemetry_Update(const RobotContext *context)
{
  (void)context;
}

void Telemetry_EfwUpdate(void)
{
  Telemetry_Update(RobotContext_Global());
}

#include "efw_stm32_bsp.h"

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
  if ((huart == &huart3) && (efw_stm32_bsp_uart3_dma_rx_pending() != 0U)) {
    efw_stm32_bsp_uart3_dma_rx_complete();
  }
}

void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart)
{
  if ((huart == &huart3) && (efw_stm32_bsp_uart3_dma_tx_pending() != 0U)) {
    efw_stm32_bsp_uart3_dma_tx_complete();
  }
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
  if ((huart == &huart3) &&
      ((efw_stm32_bsp_uart3_dma_rx_pending() != 0U) ||
       (efw_stm32_bsp_uart3_dma_tx_pending() != 0U))) {
    efw_stm32_bsp_uart3_dma_error();
  }
}

#endif
