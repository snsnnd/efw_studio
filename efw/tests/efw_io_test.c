#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "efw/io.h"
#include "efw/platform/host.h"

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint32_t hal_init_calls;
static uint32_t comm_open_calls;
static uint32_t comm_close_calls;

static efw_status_t hal_init(void *ctx)
{
    (void)ctx;
    ++hal_init_calls;
    return EFW_OK;
}

static efw_status_t comm_open(void *ctx)
{
    (void)ctx;
    ++comm_open_calls;
    return EFW_OK;
}

static efw_status_t comm_close(void *ctx)
{
    (void)ctx;
    ++comm_close_calls;
    return EFW_OK;
}

static efw_status_t comm_send(void *ctx, const uint8_t *data, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

static efw_status_t comm_recv(void *ctx, uint8_t *data, uint16_t len, uint16_t *actual)
{
    (void)ctx;
    (void)data;
    (void)len;
    if (actual) *actual = 0u;
    return EFW_OK;
}

int main(void)
{
    static const efw_hal_ops_t hal = {
        .base = { "io_hal", EFW_IO_KIND_HAL, 0 },
        EFW_HAL_GPIO, 0u,
        hal_init, 0, 0, 0, 0
    };
    static const efw_comm_ops_t comm = {
        { "io_comm", EFW_IO_KIND_COMM, 0 },
        EFW_COMM_UART, "io_hal",
        comm_open, comm_close, comm_send, comm_recv
    };
    efw_hal_handle_t hal_handle;
    efw_comm_handle_t comm_handle;

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_hal_register(&hal) == EFW_OK);
    CHECK(efw_comm_register(&comm) == EFW_OK);
    CHECK(efw_hal_get_handle(hal.base.name, &hal_handle) == EFW_OK);
    CHECK(efw_comm_get_handle(comm.base.name, &comm_handle) == EFW_OK);

    CHECK(efw_io_handle_from_hal(hal_handle) == hal_handle);
    CHECK(efw_io_handle_to_hal(efw_io_handle_from_hal(hal_handle)) == hal_handle);
    CHECK(efw_io_handle_from_comm(comm_handle) == comm_handle);
    CHECK(efw_io_handle_to_comm(efw_io_handle_from_comm(comm_handle)) == comm_handle);

    CHECK(efw_io_open(efw_io_handle_from_hal(hal_handle)) == EFW_OK);
    CHECK(hal_init_calls == 1u);
    CHECK(efw_io_close(efw_io_handle_from_hal(hal_handle)) == EFW_OK);
    CHECK(efw_io_open(efw_io_handle_from_comm(comm_handle)) == EFW_OK);
    CHECK(comm_open_calls == 1u);
    CHECK(efw_io_close(efw_io_handle_from_comm(comm_handle)) == EFW_OK);
    CHECK(comm_close_calls == 1u);
    CHECK(efw_io_open(0u) == EFW_ERR_INVALID_HANDLE);
    CHECK(efw_io_close(0u) == EFW_ERR_INVALID_HANDLE);
    return 0;
}
