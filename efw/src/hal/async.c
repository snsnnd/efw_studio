#include "efw/core/config.h"
#include "efw/core/lifecycle.h"
#include "efw/hal/async.h"
#include "efw/hal/hal.h"
#include "internal/io_internal.h"
#include "efw/platform/platform.h"

#if EFW_ENABLE_HAL

static efw_status_t async_require_start(void)
{
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (state == EFW_LIFECYCLE_SAFE_STOP) return EFW_ERR_INVALID_STATE;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    return EFW_OK;
}

static efw_hal_async_state_t async_state_load(const efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;
    efw_hal_async_state_t state;
    if (!request) return EFW_HAL_ASYNC_ERROR;
    critical_state = efw_platform_critical_enter();
    state = (efw_hal_async_state_t)request->state;
    efw_platform_critical_exit(critical_state);
    return state;
}

static efw_status_t async_require_request(const efw_hal_async_request_t *request)
{
    if (!request) return EFW_ERR_INVALID;
    if (async_state_load(request) > EFW_HAL_ASYNC_CANCELED) return EFW_ERR_INVALID_STATE;
    return EFW_OK;
}

static efw_status_t async_mark_pending(efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;
    efw_hal_async_state_t state;
    efw_status_t s = async_require_request(request);
    if (s != EFW_OK) return s;
    if (request->direction > EFW_HAL_ASYNC_WRITE) return EFW_ERR_INVALID;

    critical_state = efw_platform_critical_enter();
    state = (efw_hal_async_state_t)request->state;
    if (state == EFW_HAL_ASYNC_PENDING) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_BUSY;
    }
    request->actual = 0u;
    request->result = EFW_ERR_NOT_READY;
    efw_platform_memory_barrier();
    request->state = EFW_HAL_ASYNC_PENDING;
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_hal_async_slot_claim(efw_hal_async_request_t **slot,
                                      efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;

    if (!slot || !request) return EFW_ERR_INVALID;
    critical_state = efw_platform_critical_enter();
    if (request->state != EFW_HAL_ASYNC_PENDING) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_INVALID_STATE;
    }
    if (*slot) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_BUSY;
    }
    *slot = request;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

void efw_hal_async_slot_release(efw_hal_async_request_t **slot,
                                efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;

    if (!slot) return;
    critical_state = efw_platform_critical_enter();
    if (*slot == request) {
        *slot = 0;
        efw_platform_memory_barrier();
    }
    efw_platform_critical_exit(critical_state);
}

bool efw_hal_async_slot_matches(efw_hal_async_request_t *const *slot,
                                const efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;
    bool matches;

    if (!slot || !request) return false;
    critical_state = efw_platform_critical_enter();
    matches = (*slot == request);
    efw_platform_critical_exit(critical_state);
    return matches;
}

bool efw_hal_async_slot_has_request(efw_hal_async_request_t *const *slot)
{
    efw_platform_critical_state_t critical_state;
    bool occupied;

    if (!slot) return false;
    critical_state = efw_platform_critical_enter();
    occupied = *slot != 0;
    efw_platform_critical_exit(critical_state);
    return occupied;
}

void efw_hal_async_slot_finish(efw_hal_async_request_t **slot,
                               bool check_direction,
                               efw_hal_async_direction_t direction,
                               efw_status_t status,
                               bool use_request_length,
                               uint16_t actual)
{
    efw_hal_async_request_t *request;
    efw_platform_critical_state_t critical_state;
    efw_status_t completion_status;
    uint16_t completion_actual;

    if (!slot) return;
    critical_state = efw_platform_critical_enter();
    request = *slot;
    if (!request || (check_direction &&
                     request->direction != (uint8_t)direction)) {
        efw_platform_critical_exit(critical_state);
        return;
    }
    completion_actual = use_request_length ? request->length : actual;
    *slot = 0;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);

    if (status == EFW_OK) {
        completion_status = efw_hal_async_complete(
            request, completion_actual);
        if (completion_status != EFW_OK) {
            (void)efw_hal_async_fail(request, completion_status);
        }
    } else {
        (void)efw_hal_async_fail(request, status);
    }
}

static efw_status_t async_complete_state(efw_hal_async_request_t *request,
                                          efw_hal_async_state_t state,
                                          efw_status_t result,
                                          uint16_t actual)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t s = async_require_request(request);
    if (s != EFW_OK) return s;
    if (state == EFW_HAL_ASYNC_COMPLETE && actual > request->length) {
        return EFW_ERR_RANGE;
    }

    critical_state = efw_platform_critical_enter();
    if (request->state != EFW_HAL_ASYNC_PENDING) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_INVALID_STATE;
    }
    request->actual = actual;
    request->result = result;
    efw_platform_memory_barrier();
    request->state = (uint8_t)state;
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

static efw_status_t async_start_ops(const efw_hal_ops_t *ops,
                                    efw_hal_async_request_t *request)
{
    efw_status_t s;
    if (!ops || !ops->async || !ops->async->start) return EFW_ERR_UNSUPPORTED;
    s = async_mark_pending(request);
    if (s != EFW_OK) return s;
    s = ops->async->start(ops->base.ctx, request);
    if (s != EFW_OK && efw_hal_async_get_state(request) == EFW_HAL_ASYNC_PENDING) {
        (void)efw_hal_async_fail(request, s);
    }
    return s;
}

static efw_status_t async_cancel_ops(const efw_hal_ops_t *ops,
                                     efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t s;
    if (!ops || !ops->async || !ops->async->cancel) return EFW_ERR_UNSUPPORTED;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    s = async_require_request(request);
    if (s != EFW_OK) return s;
    if (efw_hal_async_get_state(request) != EFW_HAL_ASYNC_PENDING) {
        return EFW_ERR_INVALID_STATE;
    }

    s = ops->async->cancel(ops->base.ctx, request);
    if (s != EFW_OK) return s;

    critical_state = efw_platform_critical_enter();
    if (request->state == EFW_HAL_ASYNC_PENDING) {
        request->actual = 0u;
        request->result = EFW_ERR_INVALID_STATE;
        efw_platform_memory_barrier();
        request->state = EFW_HAL_ASYNC_CANCELED;
    }
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

efw_status_t efw_hal_async_request_init(efw_hal_async_request_t *request,
                                        efw_hal_async_direction_t direction,
                                        void *buffer, uint16_t length, uint32_t token)
{
    if (!request || direction > EFW_HAL_ASYNC_WRITE || (length != 0u && !buffer)) {
        return EFW_ERR_INVALID;
    }
    request->state = EFW_HAL_ASYNC_IDLE;
    request->direction = (uint8_t)direction;
    request->buffer = buffer;
    request->length = length;
    request->actual = 0u;
    request->result = EFW_OK;
    request->token = token;
    request->context = 0;
    return EFW_OK;
}

efw_status_t efw_hal_async_request_set_context(efw_hal_async_request_t *request,
                                               const void *context)
{
    efw_platform_critical_state_t critical_state;
    efw_hal_async_state_t state;

    if (!request) return EFW_ERR_INVALID;
    critical_state = efw_platform_critical_enter();
    state = (efw_hal_async_state_t)request->state;
    if (state == EFW_HAL_ASYNC_PENDING) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_BUSY;
    }
    if (state > EFW_HAL_ASYNC_CANCELED) {
        efw_platform_critical_exit(critical_state);
        return EFW_ERR_INVALID_STATE;
    }
    request->context = context;
    efw_platform_memory_barrier();
    efw_platform_critical_exit(critical_state);
    return EFW_OK;
}

const void *efw_hal_async_request_get_context(
    const efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;
    const void *context;

    if (!request) return 0;
    critical_state = efw_platform_critical_enter();
    context = request->context;
    efw_platform_critical_exit(critical_state);
    return context;
}

efw_hal_async_state_t efw_hal_async_get_state(const efw_hal_async_request_t *request)
{
    return async_state_load(request);
}

efw_status_t efw_hal_async_get_result(const efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;
    efw_status_t result;
    if (!request) return EFW_ERR_INVALID;
    critical_state = efw_platform_critical_enter();
    result = request->result;
    efw_platform_critical_exit(critical_state);
    return result;
}

uint16_t efw_hal_async_get_actual(const efw_hal_async_request_t *request)
{
    efw_platform_critical_state_t critical_state;
    uint16_t actual;
    if (!request) return 0u;
    critical_state = efw_platform_critical_enter();
    actual = request->actual;
    efw_platform_critical_exit(critical_state);
    return actual;
}

efw_status_t efw_hal_async_start(const char *name, efw_hal_async_request_t *request)
{
    const efw_hal_ops_t *ops;
    efw_status_t s = async_require_start();
    if (s != EFW_OK) return s;
    if (!efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    s = efw_hal_get(name, &ops);
    return s == EFW_OK ? async_start_ops(ops, request) : s;
}

efw_status_t efw_hal_async_start_handle(efw_hal_handle_t handle,
                                        efw_hal_async_request_t *request)
{
    const efw_hal_ops_t *ops;
    efw_status_t s = async_require_start();
    if (s != EFW_OK) return s;
    if (!efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    s = efw_hal_get_by_handle(handle, &ops);
    return s == EFW_OK ? async_start_ops(ops, request) : s;
}

efw_status_t efw_hal_async_cancel(const char *name, efw_hal_async_request_t *request)
{
    const efw_hal_ops_t *ops;
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    efw_status_t s;
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (!efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    s = efw_hal_get(name, &ops);
    return s == EFW_OK ? async_cancel_ops(ops, request) : s;
}

efw_status_t efw_hal_async_cancel_handle(efw_hal_handle_t handle,
                                         efw_hal_async_request_t *request)
{
    const efw_hal_ops_t *ops;
    efw_lifecycle_state_t state = efw_lifecycle_get_state();
    efw_status_t s;
    if (state == EFW_LIFECYCLE_RESET) return EFW_ERR_NOT_READY;
    if (!efw_platform_is_initialized()) return EFW_ERR_NOT_READY;
    if (efw_platform_require_task_context() != EFW_OK) return EFW_ERR_INVALID_STATE;
    s = efw_hal_get_by_handle(handle, &ops);
    return s == EFW_OK ? async_cancel_ops(ops, request) : s;
}

efw_status_t efw_hal_async_complete(efw_hal_async_request_t *request, uint16_t actual)
{
    return async_complete_state(request, EFW_HAL_ASYNC_COMPLETE, EFW_OK, actual);
}

efw_status_t efw_hal_async_fail(efw_hal_async_request_t *request, efw_status_t status)
{
    if (status == EFW_OK) return EFW_ERR_INVALID;
    return async_complete_state(request, EFW_HAL_ASYNC_ERROR, status, 0u);
}

#endif
