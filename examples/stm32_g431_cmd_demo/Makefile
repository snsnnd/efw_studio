PROJECT ?= efw_g431_cmd_demo
BUILD ?= build
EFW_ROOT := $(abspath ../../efw)
DRIVER_ROOT := Drivers

CC := arm-none-eabi-gcc
OBJCOPY := arm-none-eabi-objcopy
SIZE := arm-none-eabi-size
NM := arm-none-eabi-nm
SHA256SUM := sha256sum

# Repository release budgets, intentionally below the device limits.
MAX_FLASH_BYTES ?= 36864
MAX_RAM_BYTES ?= 8192

CPU := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
DEFINES := \
	-DUSE_STM32_HAL=1 \
	-DSTM32G431xx \
	-DEFW_ENABLE_COMM=0 \
	-DEFW_ENABLE_MODULE=0 \
	-DEFW_ENABLE_SENSOR=0 \
	-DEFW_ENABLE_ACTUATOR=0 \
	-DEFW_ENABLE_ALGORITHM=0 \
	-DEFW_ENABLE_STATE_MACHINE=0
ifeq ($(LITETUNE_DIAG),1)
DEFINES += -DEFW_ENABLE_DEBUG=1 -DEFW_ENABLE_LITETUNE=1
else
DEFINES += -DEFW_ENABLE_DEBUG=0 -DEFW_ENABLE_LITETUNE=0
endif

ifeq ($(LCD_DIAG),1)
DEFINES += -DEFW_G431_LCD_DIAG=1
endif
ifeq ($(WATCHDOG_TEST),1)
ifeq ($(LCD_DIAG),1)
$(error WATCHDOG_TEST=1 cannot be combined with LCD_DIAG=1)
endif
DEFINES += -DEFW_G431_WATCHDOG_TEST=1
endif
ifeq ($(LITETUNE_DIAG),1)
ifeq ($(LCD_DIAG),1)
$(error LITETUNE_DIAG=1 cannot be combined with LCD_DIAG=1)
endif
ifeq ($(WATCHDOG_TEST),1)
$(error LITETUNE_DIAG=1 cannot be combined with WATCHDOG_TEST=1)
endif
DEFINES += -DEFW_G431_LITETUNE=1
endif
INCLUDES := \
	-ICore/Inc \
	-I$(EFW_ROOT)/include \
	-I$(DRIVER_ROOT)/CMSIS/Include \
	-I$(DRIVER_ROOT)/CMSIS/Device/ST/STM32G4xx/Include \
	-I$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Inc \
	-I.
CFLAGS := $(CPU) -std=c11 -ffunction-sections -fdata-sections -fno-common \
	-Wall -Wextra -Wpedantic -Os $(DEFINES) $(INCLUDES)
LDFLAGS := $(CPU) -TSTM32G431RBT6.ld -Wl,--gc-sections \
	-Wl,-Map=$(BUILD)/$(PROJECT).map \
	--specs=nano.specs --specs=nosys.specs \
	-Wl,--print-memory-usage
ifeq ($(LCD_DIAG),1)
# Keep the diagnostic-only image within the same repository Flash budget
# without dropping its LCD/stress validation paths.
CFLAGS += -flto
LDFLAGS += -flto
endif

CORE_SOURCES := \
	Core/Src/main.c \
	Core/Src/target_perf.c \
	Core/Src/target_lcd_diag.c \
	Core/Src/target_stress_diag.c \
	Core/Src/target_watchdog.c \
	Core/Src/efw_stm32_platform.c \
	Core/Src/stm32g4xx_hal_msp.c \
	Core/Src/stm32g4xx_it.c \
	Core/Src/startup_stm32g431xx.c \
	$(EFW_ROOT)/src/efw_all.c \
	$(EFW_ROOT)/src/hal/hal_adapter_stm32.c
HAL_SOURCES := \
	$(DRIVER_ROOT)/CMSIS/Device/ST/STM32G4xx/system_stm32g4xx.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_adc.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_adc_ex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_cortex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_dma.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_dma_ex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_flash.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_flash_ex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_flash_ramfunc.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_gpio.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_pwr.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_pwr_ex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_rcc.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_rcc_ex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_tim.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_tim_ex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_uart.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_hal_uart_ex.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_ll_adc.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_ll_gpio.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_ll_pwr.c \
	$(DRIVER_ROOT)/STM32G4xx_HAL_Driver/Src/stm32g4xx_ll_utils.c
SOURCES := $(CORE_SOURCES) $(HAL_SOURCES)
ifeq ($(WATCHDOG_TEST),1)
SOURCES += Core/Src/target_watchdog_test.c
endif
ifeq ($(LITETUNE_DIAG),1)
SOURCES += Core/Src/target_litetune.c
endif
OBJECTS := $(addprefix $(BUILD)/,$(notdir $(SOURCES:.c=.o)))
DEPFILES := $(OBJECTS:.o=.d)
HASH_MANIFEST ?= release.sha256
HASH_FILES := \
	$(BUILD)/$(PROJECT).elf \
	$(BUILD)/$(PROJECT).bin \
	$(BUILD)/$(PROJECT).hex
vpath %.c $(sort $(dir $(SOURCES)))

.PHONY: all clean size size-check hash hash-check undefined-check ordinary-symbol-check release-check flash diag litetune-test litetune-symbol-check watchdog-test watchdog-symbol-check

all: $(BUILD)/$(PROJECT).elf $(BUILD)/$(PROJECT).bin $(BUILD)/$(PROJECT).hex size-check

$(BUILD):
	mkdir -p $@

$(BUILD)/%.o: %.c | $(BUILD)
	$(CC) $(CFLAGS) -MMD -MP -MF $(BUILD)/$*.d -c $< -o $@

$(BUILD)/$(PROJECT).elf: $(OBJECTS) STM32G431RBT6.ld | $(BUILD)
	$(CC) $(LDFLAGS) $(OBJECTS) -o $@

$(BUILD)/$(PROJECT).bin: $(BUILD)/$(PROJECT).elf
	$(OBJCOPY) -O binary $< $@

$(BUILD)/$(PROJECT).hex: $(BUILD)/$(PROJECT).elf
	$(OBJCOPY) -O ihex $< $@

size: $(BUILD)/$(PROJECT).elf
	$(SIZE) $<

size-check: $(BUILD)/$(PROJECT).elf
	@set -- $$($(SIZE) $< | awk 'NR == 2 { print $$1, $$2, $$3 }'); \
	flash_bytes=$$(($$1 + $$2)); \
	ram_bytes=$$(($$2 + $$3)); \
	if [ "$$flash_bytes" -gt "$(MAX_FLASH_BYTES)" ]; then \
		echo "size-check: Flash $${flash_bytes} B exceeds $(MAX_FLASH_BYTES) B" >&2; \
		exit 1; \
	fi; \
	if [ "$$ram_bytes" -gt "$(MAX_RAM_BYTES)" ]; then \
		echo "size-check: RAM $${ram_bytes} B exceeds $(MAX_RAM_BYTES) B" >&2; \
		exit 1; \
	fi; \
	echo "size-check: Flash $${flash_bytes}/$(MAX_FLASH_BYTES) B, RAM $${ram_bytes}/$(MAX_RAM_BYTES) B"

hash: $(HASH_FILES)
	$(SHA256SUM) $(HASH_FILES)

hash-check: $(HASH_FILES)
	@test -f "$(HASH_MANIFEST)" || { echo "hash-check: missing $(HASH_MANIFEST)" >&2; exit 1; }
	@$(SHA256SUM) --strict --check "$(HASH_MANIFEST)"

undefined-check: $(BUILD)/$(PROJECT).elf
	@undefined="$$($(NM) -u "$<")"; \
	if [ -n "$$undefined" ]; then \
		echo "undefined-check: unresolved symbols:" >&2; \
		echo "$$undefined" >&2; \
		exit 1; \
	fi; \
	echo "undefined-check: none"

release-check: all hash-check undefined-check ordinary-symbol-check
	@echo "release-check: G431 image satisfies size, hash, undefined-symbol, and ordinary-symbol gates"

ordinary-symbol-check: $(BUILD)/$(PROJECT).elf
	@test "$(LCD_DIAG)" != "1" || { echo "ordinary-symbol-check: LCD_DIAG=1 is diagnostic-only" >&2; exit 1; }
	@test "$(WATCHDOG_TEST)" != "1" || { echo "ordinary-symbol-check: WATCHDOG_TEST=1 is test-only" >&2; exit 1; }
	@test "$(LITETUNE_DIAG)" != "1" || { echo "ordinary-symbol-check: LITETUNE_DIAG=1 is diagnostic-only" >&2; exit 1; }
	@if $(NM) "$<" | grep -Eq '[[:space:]](target_lcd_|target_stress_|g_lcd_|g_stress_|g_watchdog_test_trigger|target_watchdog_test)'; then \
		echo "ordinary-symbol-check: diagnostic/test-only symbols present" >&2; \
		$(NM) "$<" | grep -E '[[:space:]](target_lcd_|target_stress_|g_lcd_|g_stress_|g_watchdog_test_trigger|target_watchdog_test)'; \
		exit 1; \
	fi
	@echo "ordinary-symbol-check: no diagnostic/test-only symbols"

diag:
	$(MAKE) BUILD=build-lcd-diag LCD_DIAG=1 all

litetune-test:
	$(MAKE) BUILD=build-litetune PROJECT=efw_g431_litetune_diag LITETUNE_DIAG=1 \
		MAX_FLASH_BYTES=65536 MAX_RAM_BYTES=30720 all undefined-check litetune-symbol-check

litetune-symbol-check: $(BUILD)/$(PROJECT).elf
	@test "$(LITETUNE_DIAG)" = "1" || { echo "litetune-symbol-check: LITETUNE_DIAG=1 required" >&2; exit 1; }
	@$(NM) -S --defined-only "$<" | grep -Eq '[[:space:]][Bb][[:space:]]g_litetune_tx_buffer$$' || { echo "litetune-symbol-check: missing static TX buffer" >&2; exit 1; }
	@$(NM) -S --defined-only "$<" | grep -Eq '[[:space:]][Tt][[:space:]]target_litetune_process$$' || { echo "litetune-symbol-check: missing service owner" >&2; exit 1; }
	@echo "litetune-symbol-check: target transport and service owner present"

watchdog-test:
	$(MAKE) BUILD=build-watchdog-test PROJECT=efw_g431_watchdog_test WATCHDOG_TEST=1 all undefined-check watchdog-symbol-check

watchdog-symbol-check: $(BUILD)/$(PROJECT).elf
	@test "$(WATCHDOG_TEST)" = "1" || { echo "watchdog-symbol-check: WATCHDOG_TEST=1 required" >&2; exit 1; }
	@$(NM) -S --defined-only "$<" | grep -Eq '[[:space:]][Bb][[:space:]]g_watchdog_test_trigger$$' || { echo "watchdog-symbol-check: missing trigger" >&2; exit 1; }
	@$(NM) -S --defined-only "$<" | grep -Eq '[[:space:]][Tt][[:space:]]target_watchdog_test_task$$' || { echo "watchdog-symbol-check: missing task" >&2; exit 1; }
	@echo "watchdog-symbol-check: trigger and task symbols present"

flash: $(BUILD)/$(PROJECT).bin
	pyocd flash -t stm32g431rbtx $<

clean:
	rm -rf $(BUILD)

-include $(DEPFILES)
