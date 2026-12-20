/**
 * @file    command.c
 * @brief   Static line-oriented EFW command console.
 */

#include "../internal/command.h"

#include "efw/core/config.h"
#include "efw/core/lifecycle.h"

#include <string.h>

#if EFW_ENABLE_COMMAND

#define EFW_CMD_DEFAULT_PROMPT "efw> "

static bool command_name_equal(const char *left, const char *right)
{
    if (!left || !right) return false;
    return strcmp(left, right) == 0;
}

static bool command_name_valid(const char *name)
{
    if (!name || name[0] == '\0') return false;
    while (*name != '\0') {
        if (*name == ' ' || *name == '\t' || *name == '\r' || *name == '\n') {
            return false;
        }
        ++name;
    }
    return true;
}

static efw_status_t shell_write(efw_cmd_shell_t *shell,
                                const void *data,
                                uint16_t len)
{
    if (!shell || !shell->write || (!data && len != 0u)) {
        return EFW_ERR_INVALID;
    }
    return shell->write(shell->write_user, (const uint8_t *)data, len);
}

static efw_status_t writer_write_text(efw_cmd_writer_t *writer,
                                      const char *text)
{
    size_t length;

    if (!text) return EFW_ERR_INVALID;
    length = strlen(text);
    if (length > UINT16_MAX) return EFW_ERR_RANGE;
    return efw_cmd_writer_write(writer, text, (uint16_t)length);
}

static efw_status_t writer_write_status(efw_cmd_writer_t *writer,
                                        efw_status_t status)
{
    char digits[12];
    uint32_t magnitude;
    uint8_t count = 0u;
    uint8_t i;
    efw_status_t result;

    result = writer_write_text(writer, "error: ");
    if (result != EFW_OK) return result;

    if (status < 0) {
        result = writer_write_text(writer, "-");
        if (result != EFW_OK) return result;
        magnitude = (uint32_t)(-(int32_t)status);
    } else {
        magnitude = (uint32_t)status;
    }

    do {
        digits[count++] = (char)('0' + (magnitude % 10u));
        magnitude /= 10u;
    } while (magnitude != 0u && count < (uint8_t)sizeof(digits));

    for (i = count; i > 0u; --i) {
        result = efw_cmd_writer_write(writer, &digits[i - 1u], 1u);
        if (result != EFW_OK) return result;
    }
    return EFW_OK;
}

static const char *lifecycle_state_name(efw_lifecycle_state_t state)
{
    switch (state) {
    case EFW_LIFECYCLE_RESET:
        return "RESET";
    case EFW_LIFECYCLE_CONFIGURING:
        return "CONFIGURING";
    case EFW_LIFECYCLE_FROZEN:
        return "FROZEN";
    case EFW_LIFECYCLE_RUNNING:
        return "RUNNING";
    case EFW_LIFECYCLE_MAINTENANCE:
        return "MAINTENANCE";
    case EFW_LIFECYCLE_SAFE_STOP:
        return "SAFE_STOP";
    default:
        return "UNKNOWN";
    }
}

static efw_status_t writer_write_u32_line(efw_cmd_writer_t *writer,
                                          const char *label,
                                          uint32_t value)
{
    char digits[10];
    uint8_t count = 0u;
    uint8_t i;
    efw_status_t status;

    status = writer_write_text(writer, label);
    if (status != EFW_OK) return status;
    do {
        digits[count++] = (char)('0' + (value % 10u));
        value /= 10u;
    } while (value != 0u);
    for (i = count; i > 0u; --i) {
        status = efw_cmd_writer_write(writer, &digits[i - 1u], 1u);
        if (status != EFW_OK) return status;
    }
    return writer_write_text(writer, "\r\n");
}

static const efw_cmd_descriptor_t *find_command(const efw_cmd_shell_t *shell,
                                                const char *name)
{
    uint16_t i;

    if (!shell || !name) return 0;
    for (i = 0u; i < shell->command_count; ++i) {
        if (command_name_equal(shell->commands[i].name, name)) {
            return &shell->commands[i];
        }
    }
    return 0;
}

static bool is_builtin_name(const char *name)
{
    return command_name_equal(name, "help") ||
           command_name_equal(name, "status") ||
           command_name_equal(name, "echo");
}

static efw_status_t builtin_help(efw_cmd_shell_t *shell,
                                 const efw_cmd_args_t *args,
                                 efw_cmd_writer_t *writer)
{
    const efw_cmd_descriptor_t *command;
    uint16_t i;
    efw_status_t status;

    if (args->argc > 2u) return EFW_ERR_RANGE;
    if (args->argc == 2u) {
        if (command_name_equal(args->argv[1], "help")) {
            return writer_write_text(writer, "help - list commands\r\n");
        }
        if (command_name_equal(args->argv[1], "status")) {
            return writer_write_text(writer, "status - show EFW lifecycle\r\n");
        }
        if (command_name_equal(args->argv[1], "echo")) {
            return writer_write_text(writer, "echo [args...] - echo arguments\r\n");
        }
        command = find_command(shell, args->argv[1]);
        if (!command) return EFW_ERR_NOT_FOUND;
        status = writer_write_text(writer, command->name);
        if (status != EFW_OK) return status;
        status = writer_write_text(writer, " - ");
        if (status != EFW_OK) return status;
        status = writer_write_text(writer, command->help ? command->help : "(no help)");
        if (status != EFW_OK) return status;
        return writer_write_text(writer, "\r\n");
    }

    status = writer_write_text(writer, "commands:\r\n  help - list commands\r\n");
    if (status != EFW_OK) return status;
    status = writer_write_text(writer, "  status - show EFW lifecycle\r\n");
    if (status != EFW_OK) return status;
    status = writer_write_text(writer, "  echo [args...] - echo arguments\r\n");
    if (status != EFW_OK) return status;
    for (i = 0u; i < shell->command_count; ++i) {
        status = writer_write_text(writer, "  ");
        if (status != EFW_OK) return status;
        status = writer_write_text(writer, shell->commands[i].name);
        if (status != EFW_OK) return status;
        status = writer_write_text(writer, " - ");
        if (status != EFW_OK) return status;
        status = writer_write_text(writer,
                                  shell->commands[i].help ? shell->commands[i].help : "(no help)");
        if (status != EFW_OK) return status;
        status = writer_write_text(writer, "\r\n");
        if (status != EFW_OK) return status;
    }
    return EFW_OK;
}

static efw_status_t builtin_status(efw_cmd_writer_t *writer,
                                   const efw_cmd_args_t *args)
{
    efw_status_t status;

    if (args->argc != 1u) return EFW_ERR_RANGE;
    status = writer_write_text(writer, "state: ");
    if (status != EFW_OK) return status;
    status = writer_write_text(writer, lifecycle_state_name(efw_lifecycle_get_state()));
    if (status != EFW_OK) return status;
    status = writer_write_text(writer, "\r\n");
    if (status != EFW_OK) return status;
    return writer_write_u32_line(writer, "epoch: ", efw_lifecycle_get_epoch());
}

static efw_status_t builtin_echo(efw_cmd_writer_t *writer,
                                 const efw_cmd_args_t *args)
{
    uint8_t i;
    efw_status_t status;

    for (i = 1u; i < args->argc; ++i) {
        if (i > 1u) {
            status = writer_write_text(writer, " ");
            if (status != EFW_OK) return status;
        }
        status = writer_write_text(writer, args->argv[i]);
        if (status != EFW_OK) return status;
    }
    return writer_write_text(writer, "\r\n");
}

static efw_status_t dispatch_line(efw_cmd_shell_t *shell)
{
    const efw_cmd_descriptor_t *command;
    const char *argv[EFW_CMD_MAX_ARGS];
    efw_cmd_args_t args;
    efw_cmd_writer_t writer;
    char *cursor;
    uint8_t argc = 0u;
    efw_status_t status;

    shell->line_buffer[shell->line_length] = '\0';
    cursor = shell->line_buffer;
    while (*cursor != '\0') {
        while (*cursor == ' ' || *cursor == '\t') ++cursor;
        if (*cursor == '\0') break;
        if (argc >= EFW_CMD_MAX_ARGS) return EFW_ERR_RANGE;
        argv[argc++] = cursor;
        while (*cursor != '\0' && *cursor != ' ' && *cursor != '\t') ++cursor;
        if (*cursor != '\0') {
            *cursor = '\0';
            ++cursor;
        }
    }

    if (argc == 0u) return EFW_OK;

    args.argc = argc;
    args.argv = argv;
    writer.write = shell->write;
    writer.user = shell->write_user;
    writer.status = EFW_OK;

    if (command_name_equal(args.argv[0], "help")) {
        status = builtin_help(shell, &args, &writer);
    } else if (command_name_equal(args.argv[0], "status")) {
        status = builtin_status(&writer, &args);
    } else if (command_name_equal(args.argv[0], "echo")) {
        status = builtin_echo(&writer, &args);
    } else {
        command = find_command(shell, args.argv[0]);
        if (!command) {
            status = EFW_ERR_NOT_FOUND;
        } else {
            status = command->handler(&args, &writer, command->user);
        }
    }

    if (status == EFW_OK && writer.status != EFW_OK) status = writer.status;
    return status;
}

static efw_status_t finish_line(efw_cmd_shell_t *shell)
{
    efw_status_t status;
    efw_status_t output_status;
    efw_cmd_writer_t error_writer;

    output_status = shell_write(shell, "\r\n", 2u);
    if (shell->line_overflow) {
        status = EFW_ERR_RANGE;
        output_status = shell_write(shell, "error: line too long\r\n", 22u);
    } else {
        shell->executing = 1u;
        status = dispatch_line(shell);
        shell->executing = 0u;
        if (status != EFW_OK) {
            error_writer.write = shell->write;
            error_writer.user = shell->write_user;
            error_writer.status = EFW_OK;
            if (output_status == EFW_OK) {
                output_status = writer_write_status(&error_writer, status);
            } else {
                (void)writer_write_status(&error_writer, status);
            }
            if (output_status == EFW_OK) {
                output_status = shell_write(shell, "\r\n", 2u);
            }
        }
    }

    shell->line_length = 0u;
    shell->line_overflow = 0u;
    shell->line_buffer[0] = '\0';

    if (output_status == EFW_OK) output_status = efw_cmd_prompt(shell);
    return output_status != EFW_OK ? output_status : status;
}

efw_status_t efw_cmd_init(efw_cmd_shell_t *shell,
                          const efw_cmd_config_t *config)
{
    uint16_t i;
    uint16_t j;

    if (!shell || !config || !config->write || !config->line_buffer ||
        config->line_capacity < 2u) {
        return EFW_ERR_INVALID;
    }
    if (config->command_count > 0u && !config->commands) {
        return EFW_ERR_INVALID;
    }
    for (i = 0u; i < config->command_count; ++i) {
        const efw_cmd_descriptor_t *command = &config->commands[i];
        if (!command_name_valid(command->name) || !command->handler ||
            is_builtin_name(command->name)) {
            return EFW_ERR_INVALID;
        }
        for (j = 0u; j < i; ++j) {
            if (command_name_equal(command->name, config->commands[j].name)) {
                return EFW_ERR_ALREADY_EXISTS;
            }
        }
    }

    shell->write = config->write;
    shell->write_user = config->write_user;
    shell->commands = config->commands;
    shell->command_count = config->command_count;
    shell->line_buffer = config->line_buffer;
    shell->line_capacity = config->line_capacity;
    shell->line_length = 0u;
    shell->prompt = config->prompt ? config->prompt : EFW_CMD_DEFAULT_PROMPT;
    shell->echo_input = config->echo_input ? 1u : 0u;
    shell->line_overflow = 0u;
    shell->suppress_lf = 0u;
    shell->executing = 0u;
    shell->initialized = 1u;
    shell->line_buffer[0] = '\0';
    return EFW_OK;
}

bool efw_cmd_is_initialized(const efw_cmd_shell_t *shell)
{
    return shell && shell->initialized && shell->write && shell->line_buffer &&
           shell->prompt && shell->line_capacity >= 2u;
}

efw_status_t efw_cmd_writer_write(efw_cmd_writer_t *writer,
                                  const void *data,
                                  uint16_t len)
{
    efw_status_t status;

    if (!writer || !writer->write || (!data && len != 0u)) {
        return EFW_ERR_INVALID;
    }
    if (writer->status != EFW_OK) return writer->status;
    status = writer->write(writer->user, (const uint8_t *)data, len);
    if (status != EFW_OK) writer->status = status;
    return status;
}

efw_status_t efw_cmd_writer_puts(efw_cmd_writer_t *writer,
                                 const char *text)
{
    size_t length;

    if (!text) return EFW_ERR_INVALID;
    length = strlen(text);
    if (length > UINT16_MAX) return EFW_ERR_RANGE;
    return efw_cmd_writer_write(writer, text, (uint16_t)length);
}

efw_status_t efw_cmd_prompt(efw_cmd_shell_t *shell)
{
    size_t prompt_length;

    if (!efw_cmd_is_initialized(shell)) return EFW_ERR_NOT_READY;
    prompt_length = strlen(shell->prompt);
    if (prompt_length > UINT16_MAX) return EFW_ERR_RANGE;
    return shell_write(shell, shell->prompt, (uint16_t)prompt_length);
}

efw_status_t efw_cmd_feed(efw_cmd_shell_t *shell,
                          const uint8_t *data,
                          uint16_t len)
{
    uint16_t i;
    efw_status_t result = EFW_OK;

    if (!efw_cmd_is_initialized(shell)) return EFW_ERR_NOT_READY;
    if (!data && len != 0u) return EFW_ERR_INVALID;
    if (shell->executing) return EFW_ERR_BUSY;

    for (i = 0u; i < len; ++i) {
        uint8_t byte = data[i];
        efw_status_t status = EFW_OK;

        if (shell->suppress_lf) {
            shell->suppress_lf = 0u;
            if (byte == '\n') continue;
        }

        if (byte == '\r' || byte == '\n') {
            if (byte == '\r') shell->suppress_lf = 1u;
            status = finish_line(shell);
        } else if (byte == '\b' || byte == 0x7Fu) {
            if (shell->line_length > 0u && !shell->line_overflow) {
                --shell->line_length;
                shell->line_buffer[shell->line_length] = '\0';
                if (shell->echo_input) status = shell_write(shell, "\b \b", 3u);
            }
        } else if ((byte == '\t') || (byte >= 0x20u && byte <= 0x7Eu)) {
            if (!shell->line_overflow) {
                if ((uint32_t)shell->line_length + 1u >= shell->line_capacity) {
                    shell->line_overflow = 1u;
                    status = EFW_ERR_RANGE;
                } else {
                    shell->line_buffer[shell->line_length++] = (char)byte;
                    shell->line_buffer[shell->line_length] = '\0';
                    if (shell->echo_input) status = shell_write(shell, &byte, 1u);
                }
            }
        }

        if (result == EFW_OK && status != EFW_OK) result = status;
    }
    return result;
}

#endif /* EFW_ENABLE_COMMAND */
