#ifndef EFW_SCHEDULER_INTERNAL_H
#define EFW_SCHEDULER_INTERNAL_H

#include "../internal/scheduler.h"

/* Configuration-only Module integration. Reorder these tasks in their existing
 * positions; unrelated tasks and all handles/release state remain unchanged. */
efw_status_t efw_scheduler_order_tasks(const efw_scheduler_handle_t *handles,
                                      size_t count);

/* Register a task in the paused state.  Used by the Module bridge so a
 * concurrent tick can never observe a half-configured bridge; the owner
 * resumes it after all fallible setup steps succeed. */
efw_status_t efw_scheduler_register_descriptor_paused(
    const efw_scheduler_task_descriptor_t *task);

#endif
