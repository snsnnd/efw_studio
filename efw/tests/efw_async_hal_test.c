#include "efw/efw.h"
#include "efw_test_init.h"
#include "internal/app_runtime.h"
#include "efw/io.h"
#include "efw/platform/host.h"

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

static uint8_t start_mode;
static efw_hal_async_request_t *pending_request;

static efw_status_t async_start(void *ctx, efw_hal_async_request_t *request)
{
    (void)ctx;
    if (start_mode == 0u) {
        return efw_hal_async_complete(request, request->length);
    }
    if (start_mode == 1u) {
        pending_request = request;
        return EFW_OK;
    }
    return EFW_ERR_IO;
}

static efw_status_t async_cancel(void *ctx, efw_hal_async_request_t *request)
{
    (void)ctx;
    if (pending_request != request) return EFW_ERR_INVALID_STATE;
    pending_request = 0;
    return EFW_OK;
}

int main(void)
{
    static const efw_hal_async_ops_t async_ops = { async_start, async_cancel };
    static const efw_hal_ops_t hal = {
    .base = { "async_hal", EFW_IO_KIND_HAL, 0 },
    EFW_HAL_CUSTOM,
    0u,
    0,
    0,
    0,
    0,
    &async_ops
};
    efw_hal_handle_t handle;
    efw_hal_async_request_t request;
    efw_hal_async_request_t second_request;
    efw_hal_async_request_t *slot = 0;
    uint8_t buffer[4] = { 0 };

    CHECK(efw_test_init() == EFW_OK);
    CHECK(efw_hal_async_request_init(0, EFW_HAL_ASYNC_READ,
                                     buffer, sizeof(buffer), 1u) == EFW_ERR_INVALID);
    CHECK(efw_hal_async_request_init(&request, EFW_HAL_ASYNC_READ,
                                     buffer, sizeof(buffer), 7u) == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);
    CHECK(efw_hal_register(&hal) == EFW_OK);
    CHECK(efw_hal_get_handle(hal.base.name, &handle) == EFW_OK);

    start_mode = 0u;
    CHECK(efw_hal_async_start(hal.base.name, &request) == EFW_OK);
    CHECK(efw_hal_async_get_state(&request) == EFW_HAL_ASYNC_COMPLETE);
    CHECK(efw_hal_async_get_result(&request) == EFW_OK);
    CHECK(efw_hal_async_get_actual(&request) == sizeof(buffer));
    request.direction = 2u;
    CHECK(efw_hal_async_start(hal.base.name, &request) == EFW_ERR_INVALID);
    CHECK(efw_hal_async_get_state(&request) == EFW_HAL_ASYNC_COMPLETE);

    CHECK(efw_hal_async_request_init(&request, EFW_HAL_ASYNC_WRITE,
                                      buffer, sizeof(buffer), 8u) == EFW_OK);
    start_mode = 1u;
    CHECK(efw_hal_async_start_handle(handle, &request) == EFW_OK);
    CHECK(pending_request == &request);
    CHECK(efw_hal_async_get_state(&request) == EFW_HAL_ASYNC_PENDING);
    CHECK(efw_hal_async_complete(&request, 3u) == EFW_OK);
    CHECK(efw_hal_async_get_state(&request) == EFW_HAL_ASYNC_COMPLETE);
    CHECK(efw_hal_async_get_actual(&request) == 3u);
    CHECK(efw_hal_async_complete(&request, 4u) == EFW_ERR_INVALID_STATE);

    CHECK(efw_hal_async_request_init(&request, EFW_HAL_ASYNC_WRITE,
                                     buffer, sizeof(buffer), 11u) == EFW_OK);
    start_mode = 1u;
    CHECK(efw_hal_async_start(hal.base.name, &request) == EFW_OK);
    CHECK(efw_hal_async_slot_claim(&slot, &request) == EFW_OK);
    CHECK(efw_hal_async_slot_has_request(&slot));
    CHECK(efw_hal_async_slot_matches(&slot, &request));
    CHECK(efw_hal_async_request_init(&second_request, EFW_HAL_ASYNC_READ,
                                     buffer, sizeof(buffer), 12u) == EFW_OK);
    CHECK(efw_hal_async_start(hal.base.name, &second_request) == EFW_OK);
    CHECK(efw_hal_async_slot_claim(&slot, &second_request) == EFW_ERR_BUSY);
    CHECK(efw_hal_async_get_state(&second_request) == EFW_HAL_ASYNC_PENDING);
    CHECK(efw_hal_async_complete(&second_request, 0u) == EFW_OK);
    efw_hal_async_slot_finish(&slot, true, EFW_HAL_ASYNC_READ,
                              EFW_OK, false, sizeof(buffer));
    CHECK(efw_hal_async_slot_has_request(&slot));
    efw_hal_async_slot_finish(&slot, true, EFW_HAL_ASYNC_WRITE,
                              EFW_OK, false, (uint16_t)(sizeof(buffer) + 1u));
    CHECK(!efw_hal_async_slot_has_request(&slot));
    CHECK(efw_hal_async_get_state(&request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&request) == EFW_ERR_RANGE);

    CHECK(efw_hal_async_request_init(&request, EFW_HAL_ASYNC_READ,
                                     buffer, sizeof(buffer), 9u) == EFW_OK);
    start_mode = 2u;
    CHECK(efw_hal_async_start(hal.base.name, &request) == EFW_ERR_IO);
    CHECK(efw_hal_async_get_state(&request) == EFW_HAL_ASYNC_ERROR);
    CHECK(efw_hal_async_get_result(&request) == EFW_ERR_IO);

    CHECK(efw_hal_async_request_init(&request, EFW_HAL_ASYNC_READ,
                                     buffer, sizeof(buffer), 10u) == EFW_OK);
    start_mode = 1u;
    CHECK(efw_hal_async_start(hal.base.name, &request) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_FROZEN) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_RUNNING) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) == EFW_OK);
    CHECK(efw_lifecycle_transition(EFW_LIFECYCLE_SAFE_STOP) == EFW_OK);
    CHECK(efw_hal_async_cancel_handle(handle, &request) == EFW_OK);
    CHECK(efw_hal_async_get_state(&request) == EFW_HAL_ASYNC_CANCELED);
    CHECK(efw_hal_async_get_result(&request) == EFW_ERR_INVALID_STATE);

    return 0;
}
