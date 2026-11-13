/**
 * @file    command.h
 * @brief   Static line-oriented command console for the EFW control plane.
 *
 * The console is transport-neutral: an application feeds received bytes from
 * its UART/USB/CAN transport and provides one output callback. All storage is
 * supplied by the caller. Command handlers run synchronously in the caller's
 * context and are intended for a main-loop or other non-ISR control-plane
 * context, not for a hard real-time task or interrupt.
 */

#ifndef EFW_COMMAND_H
#define EFW_COMMAND_H

#include "efw/core/common.h"
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#ifndef EFW_CMD_MAX_ARGS
/** Maximum number of whitespace-separated arguments passed to a handler. */
#define EFW_CMD_MAX_ARGS 8u
#endif

#if EFW_CMD_MAX_ARGS < 1u || EFW_CMD_MAX_ARGS > UINT8_MAX
#error "EFW_CMD_MAX_ARGS must be in the range 1..UINT8_MAX"
#endif

/** @brief Write bytes to the terminal transport. */
typedef efw_status_t (*efw_cmd_write_fn)(void *user,
                                         const uint8_t *data,
                                         uint16_t len);

typedef struct efw_cmd_writer efw_cmd_writer_t;

/** @brief Parsed command arguments; argv points into the shell line buffer. */
typedef struct {
    uint8_t argc;
    const char *const *argv;
} efw_cmd_args_t;

/** @brief Command callback. The writer is valid only for the callback. */
typedef efw_status_t (*efw_cmd_handler_fn)(const efw_cmd_args_t *args,
                                           efw_cmd_writer_t *writer,
                                           void *user);

/** @brief One statically registered application command. */
typedef struct {
    const char *name;
    const char *help;
    efw_cmd_handler_fn handler;
    void *user;
} efw_cmd_descriptor_t;

/**
 * @brief Output helper passed to command callbacks.
 *
 * A writer does not own the transport or buffer. The output callback must
 * either finish writing the bytes before returning or copy/queue them for
 * later transmission. It must not retain the data pointer itself.
 */
struct efw_cmd_writer {
    efw_cmd_write_fn write;
    void *user;
    efw_status_t status;
};

typedef struct {
    efw_cmd_write_fn write;
    void *write_user;
    const efw_cmd_descriptor_t *commands;
    uint16_t command_count;
    char *line_buffer;
    uint16_t line_capacity; /**< Includes the terminating NUL byte. */
    const char *prompt;     /**< NULL selects the default "efw> " prompt. */
    uint8_t echo_input;
} efw_cmd_config_t;

/** @brief Runtime state; storage is owned by the caller. */
typedef struct {
    efw_cmd_write_fn write;
    void *write_user;
    const efw_cmd_descriptor_t *commands;
    uint16_t command_count;
    char *line_buffer;
    uint16_t line_capacity;
    uint16_t line_length;
    const char *prompt;
    uint8_t echo_input;
    uint8_t line_overflow;
    uint8_t suppress_lf;
    uint8_t executing;
    uint8_t initialized;
} efw_cmd_shell_t;

/** @brief Initialize a shell using caller-owned descriptors and line storage. */
efw_status_t efw_cmd_init(efw_cmd_shell_t *shell,
                          const efw_cmd_config_t *config);

/** @brief Return whether the shell passed successful initialization. */
bool efw_cmd_is_initialized(const efw_cmd_shell_t *shell);

/** @brief Emit the configured prompt. */
efw_status_t efw_cmd_prompt(efw_cmd_shell_t *shell);

/**
 * @brief Feed terminal bytes and execute complete lines.
 *
 * Whitespace separates arguments. CR, LF, and CRLF terminate a line.
 * Backspace and DEL edit the current line when echo is enabled. This function
 * may invoke a command handler and therefore must not be called from an ISR.
 * A command error is returned after its error text and prompt have been
 * emitted; input framing/output errors are returned as well.
 */
efw_status_t efw_cmd_feed(efw_cmd_shell_t *shell,
                          const uint8_t *data,
                          uint16_t len);

/** @brief Write raw bytes from a command handler. */
efw_status_t efw_cmd_writer_write(efw_cmd_writer_t *writer,
                                  const void *data,
                                  uint16_t len);

/** @brief Write a NUL-terminated string from a command handler. */
efw_status_t efw_cmd_writer_puts(efw_cmd_writer_t *writer,
                                 const char *text);

#ifdef __cplusplus
}
#endif

#endif /* EFW_COMMAND_H */
