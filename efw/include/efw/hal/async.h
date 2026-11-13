#ifndef EFW_HAL_ASYNC_H
#define EFW_HAL_ASYNC_H

#include "efw/core/common.h"
#include "efw/core/handle.h"

/** @brief 异步 HAL 请求的生命周期。 */
typedef enum {
    EFW_HAL_ASYNC_IDLE = 0,
    EFW_HAL_ASYNC_PENDING,
    EFW_HAL_ASYNC_COMPLETE,
    EFW_HAL_ASYNC_ERROR,
    EFW_HAL_ASYNC_CANCELED
} efw_hal_async_state_t;

/** @brief 异步请求的数据方向。 */
typedef enum {
    EFW_HAL_ASYNC_READ = 0,
    EFW_HAL_ASYNC_WRITE
} efw_hal_async_direction_t;

/**
 * @brief 应用拥有的异步请求对象。
 *
 * buffer、请求对象和其上下文均由调用方拥有；HAL 只在 PENDING 期间借用
 * buffer，不复制、不释放。完成/失败回调可以在 ISR 或 DMA completion path
 * 调用 `efw_hal_async_complete()` / `efw_hal_async_fail()`。
 */
typedef struct {
    volatile uint8_t state;
    uint8_t direction;
    void *buffer;
    uint16_t length;
    uint16_t actual;
    efw_status_t result;
    uint32_t token;
    /**
     * Optional adapter-specific request parameters. The pointer is borrowed
     * and must remain valid, unchanged, and caller-owned while the request is
     * PENDING. It may only be changed while the request is not PENDING.
     */
    const void *context;
} efw_hal_async_request_t;

/** @brief 启动一次异步传输；返回 EFW_OK 后请求必须保持 PENDING 或进入终态。 */
typedef efw_status_t (*efw_hal_async_start_fn)(void *ctx,
                                               efw_hal_async_request_t *request);

/** @brief 请求取消一次 PENDING 传输；完成后由框架标记为 CANCELED。 */
typedef efw_status_t (*efw_hal_async_cancel_fn)(void *ctx,
                                                efw_hal_async_request_t *request);

/** @brief HAL 的可选异步能力表。 */
typedef struct {
    efw_hal_async_start_fn start;
    efw_hal_async_cancel_fn cancel;
} efw_hal_async_ops_t;

/** @brief 初始化一个可复用的应用拥有请求。 */
efw_status_t efw_hal_async_request_init(efw_hal_async_request_t *request,
                                        efw_hal_async_direction_t direction,
                                        void *buffer, uint16_t length, uint32_t token);

/** @brief Bind borrowed adapter-specific parameters while not PENDING. */
efw_status_t efw_hal_async_request_set_context(efw_hal_async_request_t *request,
                                               const void *context);
/** @brief Read the borrowed adapter-specific parameters. */
const void *efw_hal_async_request_get_context(
    const efw_hal_async_request_t *request);

/** @brief 读取请求状态；请求对象仍由调用方保持有效。 */
efw_hal_async_state_t efw_hal_async_get_state(const efw_hal_async_request_t *request);
/** @brief 读取最近一次完成/失败/取消结果。 */
efw_status_t efw_hal_async_get_result(const efw_hal_async_request_t *request);
/** @brief 读取最近一次完成的实际字节数。 */
uint16_t efw_hal_async_get_actual(const efw_hal_async_request_t *request);

/**
 * @brief Claim one adapter-owned in-flight request slot.
 *
 * The request must already be PENDING. The adapter borrows the request and
 * its buffer until a terminal callback releases the slot. A busy slot
 * returns EFW_ERR_BUSY without changing the slot or the request already
 * occupying it.
 */
efw_status_t efw_hal_async_slot_claim(efw_hal_async_request_t **slot,
                                      efw_hal_async_request_t *request);
/** @brief Release a slot only when it still owns the specified request. */
void efw_hal_async_slot_release(efw_hal_async_request_t **slot,
                                efw_hal_async_request_t *request);
/** @brief Check whether a slot still owns the specified request. */
bool efw_hal_async_slot_matches(efw_hal_async_request_t *const *slot,
                                const efw_hal_async_request_t *request);
/** @brief Check whether a slot contains an in-flight request. */
bool efw_hal_async_slot_has_request(
    efw_hal_async_request_t *const *slot);
/**
 * @brief Release a slot and publish a completion or error.
 *
 * Direction checking is used by direction-specific completion callbacks;
 * error callbacks can pass false because a UART/DMA error may affect either
 * direction. Invalid completion lengths are converted to request errors so a
 * terminal callback cannot leave an adapter slot orphaned.
 */
void efw_hal_async_slot_finish(efw_hal_async_request_t **slot,
                               bool check_direction,
                               efw_hal_async_direction_t direction,
                               efw_status_t status,
                               bool use_request_length,
                               uint16_t actual);

/** @brief 按名称启动异步请求。需要已初始化的平台临界区。 */
efw_status_t efw_hal_async_start(const char *name, efw_hal_async_request_t *request);
/** @brief 按 numeric handle 启动异步请求。 */
efw_status_t efw_hal_async_start_handle(efw_handle_t handle,
                                        efw_hal_async_request_t *request);
/** @brief 按名称取消异步请求；SAFE_STOP 仍允许取消。 */
efw_status_t efw_hal_async_cancel(const char *name, efw_hal_async_request_t *request);
/** @brief 按 numeric handle 取消异步请求。 */
efw_status_t efw_hal_async_cancel_handle(efw_handle_t handle,
                                         efw_hal_async_request_t *request);

/** @brief 由 IRQ/DMA completion path 标记请求成功。 */
efw_status_t efw_hal_async_complete(efw_hal_async_request_t *request, uint16_t actual);
/** @brief 由 IRQ/DMA error path 标记请求失败。 */
efw_status_t efw_hal_async_fail(efw_hal_async_request_t *request, efw_status_t status);

#endif
