/* 由 efw-studio/compiler 生成，请勿手改。input_fingerprint=82a87468f60b139e959513358cc58e8f00c3d4d6bbec83687a7f9ee3f316733c */
#ifndef EFW_GENERATED_H
#define EFW_GENERATED_H

#include "efw/app/runtime.h"
#include "efw/core/task.h"
#include "efw_slots.h"

#ifdef __cplusplus
extern "C" {
#endif

efw_status_t efw_generated_prepare(efw_app_step_fn_t platform_init);
efw_status_t efw_generated_configure(void);
efw_status_t efw_generated_start(void);
efw_status_t efw_generated_step(void);
efw_status_t efw_generated_shutdown(void);
const char *efw_generated_input_fingerprint(void);

#ifdef __cplusplus
}
#endif

#endif /* EFW_GENERATED_H */
