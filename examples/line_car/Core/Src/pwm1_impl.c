/* 由 efw-studio 首次创建；之后归用户所有，生成器不再覆盖。 */
#include "efw/hal/hal.h"
#include <stddef.h>
#include <string.h>

efw_status_t pwm1_read(uint8_t *buf, uint16_t len, uint16_t *actual)
{
    if (actual != NULL) {
        *actual = 0u;
    }
    if (buf != NULL && len > 0u) {
        memset(buf, 0, len);
    }
    return EFW_OK;
}

efw_status_t pwm1_write(const uint8_t *buf, uint16_t len, uint16_t *actual)
{
    (void)buf;
    if (actual != NULL) {
        *actual = len;
    }
    return EFW_OK;
}
