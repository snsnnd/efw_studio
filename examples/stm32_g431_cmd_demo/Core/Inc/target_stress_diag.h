#ifndef EFW_G431_CMD_DEMO_TARGET_STRESS_DIAG_H
#define EFW_G431_CMD_DEMO_TARGET_STRESS_DIAG_H

#include "target_perf.h"

#include "efw/core/command.h"
#include "efw/core/scheduler.h"

#include <stdbool.h>

void target_stress_diag_bind(efw_g431_perf_t *perf);

efw_status_t target_stress_diag_command(const efw_cmd_args_t *args,
                                        efw_cmd_writer_t *writer,
                                        void *user);

const efw_scheduler_task_descriptor_t *target_stress_diag_task(void);
bool target_stress_diag_has_result(void);
efw_status_t target_stress_diag_report(efw_cmd_writer_t *writer);

#endif /* EFW_G431_CMD_DEMO_TARGET_STRESS_DIAG_H */
