#ifndef EFW_G431_CMD_DEMO_TARGET_LCD_DIAG_H
#define EFW_G431_CMD_DEMO_TARGET_LCD_DIAG_H

#include "efw/efw.h"
#include "efw/core/scheduler.h"

efw_status_t target_lcd_diag_init(void);
const efw_scheduler_task_descriptor_t *target_lcd_diag_task(void);

#endif /* EFW_G431_CMD_DEMO_TARGET_LCD_DIAG_H */
