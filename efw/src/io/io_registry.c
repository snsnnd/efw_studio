#include "efw/io.h"

/*
 * This file is always part of efw_io, including trimmed builds where HAL or
 * COMM is compiled out.  Dispatch only to the layers that are actually
 * declared by efw/io.h; otherwise the disabled branch would reference an
 * undeclared (and unlinked) symbol.
 */
efw_status_t efw_io_open(efw_io_handle_t handle)
{
    switch ((uint8_t)(handle >> EFW_HANDLE_TAG_SHIFT)) {
#if EFW_ENABLE_HAL
    case EFW_HANDLE_TAG_HAL:
        return efw_hal_init_device_handle(efw_io_handle_to_hal(handle));
#endif
#if EFW_ENABLE_COMM
    case EFW_HANDLE_TAG_COMM:
        return efw_comm_open_handle(efw_io_handle_to_comm(handle));
#endif
    default:
        return EFW_ERR_INVALID_HANDLE;
    }
}

efw_status_t efw_io_close(efw_io_handle_t handle)
{
    switch ((uint8_t)(handle >> EFW_HANDLE_TAG_SHIFT)) {
#if EFW_ENABLE_HAL
    case EFW_HANDLE_TAG_HAL:
        /* HAL 没有独立的 close 语义；资源释放由 BSP 自己维护。 */
        return EFW_OK;
#endif
#if EFW_ENABLE_COMM
    case EFW_HANDLE_TAG_COMM:
        return efw_comm_close_handle(efw_io_handle_to_comm(handle));
#endif
    default:
        return EFW_ERR_INVALID_HANDLE;
    }
}
