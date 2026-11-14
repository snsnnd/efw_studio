#ifndef EFW_SCHEDULER_INTERNAL_H
#define EFW_SCHEDULER_INTERNAL_H

#include "efw/core/scheduler.h"

/* Configuration-only Module integration. Reorder these tasks in their existing
 * positions; unrelated tasks and all handles/release state remain unchanged. */
efw_status_t efw_scheduler_order_tasks(const efw_scheduler_handle_t *handles,
                                      size_t count);

#endif
