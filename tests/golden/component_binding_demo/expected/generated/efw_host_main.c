#include <stdint.h>

#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"

#ifndef EFW_HOST_TICKS
#define EFW_HOST_TICKS 100u
#endif
#ifndef EFW_HOST_TICK_MS
#define EFW_HOST_TICK_MS 1u
#endif

int main(void)
{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 1;
    if (efw_generated_configure() != EFW_OK) return 2;
    if (efw_generated_start() != EFW_OK) return 3;
    for (uint32_t i = 0u; i < EFW_HOST_TICKS; ++i) {
        efw_platform_host_advance_time(EFW_HOST_TICK_MS, EFW_HOST_TICK_MS * 1000u);
        if (efw_generated_step() != EFW_OK) return 4;
    }
    if (efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) != EFW_OK) return 5;
    if (efw_generated_shutdown() != EFW_OK) return 6;
    return 0;
}
