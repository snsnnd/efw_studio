#include "efw/io.h"

efw_status_t efw_io_open(efw_io_handle_t handle)
{
    switch ((uint8_t)(handle >> EFW_HANDLE_TAG_SHIFT)) {
    case EFW_HANDLE_TAG_HAL:
        return efw_hal_init_device_handle(efw_io_handle_to_hal(handle));
    case EFW_HANDLE_TAG_COMM:
        return efw_comm_open_handle(efw_io_handle_to_comm(handle));
    default:
        return EFW_ERR_INVALID_HANDLE;
    }
}

efw_status_t efw_io_close(efw_io_handle_t handle)
{
    switch ((uint8_t)(handle >> EFW_HANDLE_TAG_SHIFT)) {
    case EFW_HANDLE_TAG_HAL:
        /* HAL 没有独立的 close 语义；资源释放由 BSP 自己维护。 */
        return EFW_OK;
    case EFW_HANDLE_TAG_COMM:
        return efw_comm_close_handle(efw_io_handle_to_comm(handle));
    default:
        return EFW_ERR_INVALID_HANDLE;
    }
}
