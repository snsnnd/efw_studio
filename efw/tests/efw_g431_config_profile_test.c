#include "efw/core/config.h"

_Static_assert(EFW_MAX_HALS == 4, "G431 HAL profile must reserve four slots");
_Static_assert(EFW_MAX_SCHEDULER_TASKS == 4,
               "G431 scheduler profile must reserve four slots");
_Static_assert(EFW_MAX_DEPENDENCY_EDGES == 8,
               "G431 dependency profile must reserve eight edges");
_Static_assert(EFW_ERROR_HISTORY_SIZE == 4,
               "G431 keeps the generic four-entry diagnostic history");

int main(void)
{
    return 0;
}
