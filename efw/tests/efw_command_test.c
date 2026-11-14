#include "efw/efw.h"
#include "internal/app_runtime.h"
#include "internal/command.h"
#include "efw/tools.h"
#include "efw/platform/host.h"

#include <stdint.h>
#include <string.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

typedef struct {
    char data[2048];
    uint16_t length;
} output_t;

static efw_status_t capture_output(void *user, const uint8_t *data, uint16_t len)
{
    output_t *output = (output_t *)user;
    if (!output || (!data && len != 0u) ||
        (uint32_t)output->length + len >= sizeof(output->data)) {
        return EFW_ERR_RANGE;
    }
    memcpy(&output->data[output->length], data, len);
    output->length = (uint16_t)(output->length + len);
    output->data[output->length] = '\0';
    return EFW_OK;
}

static efw_status_t command_sum(const efw_cmd_args_t *args,
                                efw_cmd_writer_t *writer,
                                void *user)
{
    (void)user;
    if (!args || !writer || args->argc != 3u) return EFW_ERR_RANGE;
    if (strcmp(args->argv[1], "1") != 0 || strcmp(args->argv[2], "2") != 0) {
        return EFW_ERR_INVALID;
    }
    return efw_cmd_writer_puts(writer, "sum=3\r\n");
}

int main(void)
{
    static const efw_cmd_descriptor_t commands[] = {
        { "sum", "add two test values", command_sum, 0 },
    };
    char line[64];
    char small_line[8];
    efw_cmd_shell_t shell = { 0 };
    efw_cmd_shell_t small_shell = { 0 };
    efw_cmd_config_t config;
    efw_cmd_config_t small_config;
    output_t output = { { 0 }, 0u };
    output_t small_output = { { 0 }, 0u };
    const uint8_t first_part[] = "echo hel";
    const uint8_t second_part[] = "lo\r\n";
    const uint8_t edited[] = "echo helo\b\bllo\n";
    const uint8_t sum[] = "sum 1 2\n";
    const uint8_t unknown[] = "missing\n";
    const uint8_t too_long[] = "12345678\n";

    CHECK(efw_init() == EFW_OK);
    CHECK(efw_platform_host_init() == EFW_OK);

    memset(&config, 0, sizeof(config));
    config.write = capture_output;
    config.write_user = &output;
    config.commands = commands;
    config.command_count = (uint16_t)(sizeof(commands) / sizeof(commands[0]));
    config.line_buffer = line;
    config.line_capacity = (uint16_t)sizeof(line);
    config.echo_input = 1u;
    CHECK(efw_cmd_init(&shell, &config) == EFW_OK);
    CHECK(efw_cmd_is_initialized(&shell));
    CHECK(efw_cmd_prompt(&shell) == EFW_OK);
    CHECK(strcmp(output.data, "efw> ") == 0);

    CHECK(efw_cmd_feed(&shell, first_part, (uint16_t)(sizeof(first_part) - 1u)) == EFW_OK);
    CHECK(efw_cmd_feed(&shell, second_part, (uint16_t)(sizeof(second_part) - 1u)) == EFW_OK);
    CHECK(strstr(output.data, "echo hello\r\nhello\r\nefw> ") != 0);

    CHECK(efw_cmd_feed(&shell, edited, (uint16_t)(sizeof(edited) - 1u)) == EFW_OK);
    CHECK(strstr(output.data, "echo helo\b \b\b \bllo\r\nhello\r\nefw> ") != 0);

    CHECK(efw_cmd_feed(&shell, sum, (uint16_t)(sizeof(sum) - 1u)) == EFW_OK);
    CHECK(strstr(output.data, "sum 1 2\r\nsum=3\r\nefw> ") != 0);

    CHECK(efw_cmd_feed(&shell, unknown, (uint16_t)(sizeof(unknown) - 1u)) == EFW_ERR_NOT_FOUND);
    CHECK(strstr(output.data, "error: -3\r\nefw> ") != 0);

    memset(&small_config, 0, sizeof(small_config));
    small_config.write = capture_output;
    small_config.write_user = &small_output;
    small_config.line_buffer = small_line;
    small_config.line_capacity = (uint16_t)sizeof(small_line);
    CHECK(efw_cmd_init(&small_shell, &small_config) == EFW_OK);
    CHECK(efw_cmd_feed(&small_shell, too_long, (uint16_t)(sizeof(too_long) - 1u)) == EFW_ERR_RANGE);
    CHECK(strstr(small_output.data, "error: line too long\r\nefw> ") != 0);

    return 0;
}
