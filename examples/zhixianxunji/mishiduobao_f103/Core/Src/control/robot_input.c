#include "main.h"
#include "robot_input.h"

typedef struct {
  GPIO_TypeDef *port;
  uint16_t pin;
  uint8_t raw_previous;
  uint8_t stable;
  uint8_t same_count;
} Button;

static Button key_role;
static Button key_start;
static Button key_pause;
static Button key_reset;

static void ButtonInit(Button *button, GPIO_TypeDef *port, uint16_t pin)
{
  button->port = port;
  button->pin = pin;
  button->raw_previous = 0U;
  button->stable = 0U;
  button->same_count = 0U;
}

static uint8_t ButtonPressed(Button *button)
{
  uint8_t raw = (HAL_GPIO_ReadPin(button->port, button->pin) == GPIO_PIN_RESET) ? 1U : 0U;
  if (raw == button->raw_previous) {
    if (button->same_count < 3U) ++button->same_count;
  } else {
    button->raw_previous = raw;
    button->same_count = 0U;
  }
  if ((button->same_count >= 3U) && (button->stable != raw)) {
    button->stable = raw;
    return (raw != 0U) ? 1U : 0U;
  }
  return 0U;
}

void RobotInput_Init(void)
{
  ButtonInit(&key_role, KEY_ROLE_GPIO_Port, KEY_ROLE_Pin);
  ButtonInit(&key_start, KEY_START_GPIO_Port, KEY_START_Pin);
  ButtonInit(&key_pause, KEY_PAUSE_GPIO_Port, KEY_PAUSE_Pin);
  ButtonInit(&key_reset, KEY_RESET_GPIO_Port, KEY_RESET_Pin);
}

/* @efw.function type=actuator.custom label="按键初始化" */
void RobotInput_EfwInit(void)
{
  RobotInput_Init();
}

uint8_t RobotInput_Poll(void)
{
  uint8_t events = 0U;
  if (ButtonPressed(&key_role)) events |= ROBOT_INPUT_ROLE;
  if (ButtonPressed(&key_start)) events |= ROBOT_INPUT_START;
  if (ButtonPressed(&key_pause)) events |= ROBOT_INPUT_PAUSE;
  if (ButtonPressed(&key_reset)) events |= ROBOT_INPUT_RESET;
  return events;
}
