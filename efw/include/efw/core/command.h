#ifndef EFW_CORE_COMMAND_H
#define EFW_CORE_COMMAND_H

/**
 * @file command.h
 * @brief Static line-oriented command console for the EFW control plane.
 *
 * The console is transport-neutral. Applications provide storage and feed
 * received bytes from their selected transport.
 */

#include "efw/core/common.h"
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#ifndef EFW_CMD_MAX_ARGS
#define EFW_CMD_MAX_ARGS 8u
#endif

#if EFW_CMD_MAX_ARGS < 1u || EFW_CMD_MAX_ARGS > UINT8_MAX
#error "EFW_CMD_MAX_ARGS must be in the range 1..UINT8_MAX"
#endif

typedef efw_status_t (*efw_cmd_write_fn)(void *user,
                                         const uint8_t *data,
                                         uint16_t len);

typedef struct efw_cmd_writer efw_cmd_writer_t;

typedef struct {
    uint8_t argc;
    const char *const *argv;
} efw_cmd_args_t;

typedef efw_status_t (*efw_cmd_handler_fn)(const efw_cmd_args_t *args,
                                           efw_cmd_writer_t *writer,
                                           void *user);

typedef struct {
    const char *name;
    const char *help;
    efw_cmd_handler_fn handler;
    void *user;
} efw_cmd_descriptor_t;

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
    uint16_t line_capacity;
    const char *prompt;
    uint8_t echo_input;
} efw_cmd_config_t;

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

efw_status_t efw_cmd_init(efw_cmd_shell_t *shell,
                          const efw_cmd_config_t *config);
bool efw_cmd_is_initialized(const efw_cmd_shell_t *shell);
efw_status_t efw_cmd_prompt(efw_cmd_shell_t *shell);
efw_status_t efw_cmd_feed(efw_cmd_shell_t *shell,
                          const uint8_t *data,
                          uint16_t len);
efw_status_t efw_cmd_writer_write(efw_cmd_writer_t *writer,
                                  const void *data,
                                  uint16_t len);
efw_status_t efw_cmd_writer_puts(efw_cmd_writer_t *writer,
                                 const char *text);

#ifdef __cplusplus
}
#endif

#endif
