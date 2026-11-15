/* 由 efw-studio 首次创建；之后归用户所有，生成器不再覆盖。 */
#include "efw/device/sensor/line_tracking.h"
#include <stddef.h>
#include <string.h>

efw_status_t line1_read(efw_line_tracking_data_t *out)
{
    if (out == NULL) {
        return EFW_ERR_INVALID;
    }
    memset(out, 0, sizeof(*out));
    out->count = 8u;
    out->value[out->count / 2u] = 1u;
    return EFW_OK;
}
