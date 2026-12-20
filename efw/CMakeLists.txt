cmake_minimum_required(VERSION 3.16)

project(efw LANGUAGES C)

# MSVC defaults to the active code page and does not fully enable C11 atomics.
# Both are required by EFW's UTF-8 sources and <stdatomic.h> usage; without
# them the documented /W4 /WX host build fails before reaching project code.
if(MSVC)
    add_compile_options(/utf-8 /experimental:c11atomics)
endif()

option(EFW_BUILD_TESTS "Build EFW host smoke tests" ON)
option(EFW_ENABLE_DEBUG_BUILD "Compile EFW debug sources" OFF)
option(EFW_BUILD_EXAMPLES "Build EFW Host examples" OFF)
option(EFW_BUILD_BENCHMARKS "Build EFW host micro-benchmarks (not part of ctest)" OFF)

option(EFW_BUILD_CORE "Build the EFW core runtime library" ON)
option(EFW_BUILD_IO "Build the EFW IO library" ON)
option(EFW_BUILD_DEVICES "Build the EFW device library" ON)
option(EFW_BUILD_COMPUTE "Build the EFW compute library" ON)
option(EFW_BUILD_LOGIC "Build the EFW logic library" ON)
option(EFW_BUILD_TOOLS "Build the EFW tools library" ON)
option(EFW_BUILD_COMPONENTS "Provide the EFW components aggregate target" ON)
option(EFW_BUILD_PLATFORM_HOST "Build the EFW host platform library" ON)

# Optional CMake-variable form of the module/driver EFW_ENABLE_* switches.
# Only variables explicitly supplied (for example -DEFW_ENABLE_COMM=0) are
# forwarded, so an unset variable keeps the header default and never fights a
# macro passed through CMAKE_C_FLAGS.  PUBLIC usage requirements propagate the
# same value to every consumer that links an EFW layer.
#
# Debug is deliberately NOT forwarded here: the debug/async/fast/runtime
# sources are activated by EFW_ENABLE_DEBUG_BUILD, and forwarding
# EFW_ENABLE_DEBUG* without it produces unresolved debug symbols.  Sub-switch
# trimming is done by editing EFW_TOOLS_SOURCES or via efw_user_config.h.
set(EFW_USER_CONFIG_SWITCHES
    HAL COMM MODULE SENSOR ACTUATOR ALGORITHM STATE_MACHINE
    EVENT SCHEDULER COMMAND ASYNC_IO HAL_STM32
    SENSOR_LINE_TRACKING SENSOR_IMU SENSOR_ENCODER
    SENSOR_ULTRASONIC SENSOR_CUSTOM ACTUATOR_MOTOR
    ALGO_PID ALGO_MOVING_AVG ALGO_LOW_PASS ALGO_RAMP
    ALGO_ENCODER_SPEED ALGO_ATTITUDE_COMPLEMENTARY)

function(efw_apply_user_config target)
    foreach(name IN LISTS EFW_USER_CONFIG_SWITCHES)
        if(DEFINED EFW_ENABLE_${name})
            if(EFW_ENABLE_${name})
                target_compile_definitions(${target} PUBLIC EFW_ENABLE_${name}=1)
            else()
                target_compile_definitions(${target} PUBLIC EFW_ENABLE_${name}=0)
            endif()
        endif()
    endforeach()
endfunction()

function(efw_apply_layer_defaults target)
    target_include_directories(${target} PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}/include"
        "${CMAKE_CURRENT_SOURCE_DIR}/src")
    target_compile_features(${target} PUBLIC c_std_11)
    efw_apply_user_config(${target})
    if(MSVC)
        target_compile_options(${target} PRIVATE /W4 /WX)
    else()
        target_compile_options(${target} PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
endfunction()

set(EFW_LAYER_TARGETS)

# Core: lifecycle, module, scheduler, communication primitives, app runtime.
if(EFW_BUILD_CORE)
    add_library(efw_core STATIC
        src/core/diagnostic.c
        src/core/dependency.c
        src/core/event.c
        src/core/init.c
        src/core/channel.c
        src/core/execution_guard.c
        src/core/lifecycle.c
        src/core/mailbox.c
        src/core/scheduler.c
        src/internal/registry.c
        src/platform/platform.c
        src/app/runtime.c
        src/module/module_registry.c
    )
    efw_apply_layer_defaults(efw_core)
    if(EFW_BUILD_TESTS OR EFW_BUILD_BENCHMARKS)
        # 手工 Module pump 只存在于测试/基准构建；生产/生成路径默认不编译。
        target_compile_definitions(efw_core PUBLIC EFW_ENABLE_MODULE_MANUAL_POLL=1)
    endif()
    if(NOT MSVC)
        target_link_libraries(efw_core PUBLIC m)
    endif()
    list(APPEND EFW_LAYER_TARGETS efw_core)
endif()

# IO: HAL registry, async HAL, STM32 adapter, COMM registry.
if(EFW_BUILD_IO)
    add_library(efw_io STATIC
        src/io/io_registry.c
        src/hal/hal_registry.c
        src/hal/hal_adapter_stm32.c
        src/hal/async.c
        src/comm/comm_registry.c
    )
    efw_apply_layer_defaults(efw_io)
    target_link_libraries(efw_io PUBLIC efw_core)
    list(APPEND EFW_LAYER_TARGETS efw_io)
endif()

# Devices: sensor and actuator registries plus concrete device drivers.
if(EFW_BUILD_DEVICES)
    add_library(efw_devices STATIC
        src/device/device_io.c
        src/device/sensor_registry.c
        src/device/sensor/custom.c
        src/device/sensor/encoder.c
        src/device/sensor/imu.c
        src/device/sensor/line_tracking.c
        src/device/sensor/ultrasonic.c
        src/device/actuator_registry.c
        src/device/actuator/motor.c
    )
    efw_apply_layer_defaults(efw_devices)
    target_link_libraries(efw_devices PUBLIC efw_core efw_io)
    list(APPEND EFW_LAYER_TARGETS efw_devices)
endif()

# Compute: algorithm registry and concrete algorithms.
if(EFW_BUILD_COMPUTE)
    add_library(efw_compute STATIC
        src/algorithm/algorithm_registry.c
        src/algorithm/control/pid.c
        src/algorithm/control/ramp.c
        src/algorithm/filter/low_pass.c
        src/algorithm/filter/moving_average.c
        src/algorithm/estimator/attitude_complementary.c
        src/algorithm/estimator/encoder_speed.c
    )
    efw_apply_layer_defaults(efw_compute)
    target_link_libraries(efw_compute PUBLIC efw_core)
    list(APPEND EFW_LAYER_TARGETS efw_compute)
endif()

# Logic: state machine and other control-flow helpers.
if(EFW_BUILD_LOGIC)
    add_library(efw_logic STATIC
        src/logic/state_machine.c
    )
    efw_apply_layer_defaults(efw_logic)
    target_link_libraries(efw_logic PUBLIC efw_core)
    list(APPEND EFW_LAYER_TARGETS efw_logic)
endif()

# Tools: command console and debug/litetune runtime.
if(EFW_BUILD_TOOLS)
    set(EFW_TOOLS_SOURCES
        src/core/command.c
        src/debug/efw_debug_litetune.c
    )
    if(EFW_ENABLE_DEBUG_BUILD)
        # All four sources are compiled together; the individual
        # EFW_ENABLE_DEBUG_FAST/ASYNC/RUNTIME macros gate the public headers in
        # efw/tools.h. Remove entries here for per-source size trimming.
        list(APPEND EFW_TOOLS_SOURCES
            src/debug/efw_debug.c
            src/debug/efw_debug_async.c
            src/debug/efw_debug_fast.c
            src/debug/efw_debug_runtime.c
        )
    endif()
    add_library(efw_tools STATIC ${EFW_TOOLS_SOURCES})
    efw_apply_layer_defaults(efw_tools)
    target_link_libraries(efw_tools PUBLIC
        efw_core efw_io efw_devices efw_compute efw_logic)
    if(EFW_ENABLE_DEBUG_BUILD)
        target_compile_definitions(efw_tools PUBLIC
            EFW_ENABLE_DEBUG=1
            EFW_ENABLE_DEBUG_ASYNC=1
            EFW_ENABLE_DEBUG_FAST=1
            EFW_ENABLE_DEBUG_RUNTIME=1
            EFW_ENABLE_LITETUNE=1)
    endif()
    list(APPEND EFW_LAYER_TARGETS efw_tools)
endif()

# Host platform backend: simulation clock and task-context helpers.
if(EFW_BUILD_PLATFORM_HOST)
    add_library(efw_platform_host STATIC src/platform/host.c)
    efw_apply_layer_defaults(efw_platform_host)
    target_link_libraries(efw_platform_host PUBLIC efw_core)
    list(APPEND EFW_LAYER_TARGETS efw_platform_host)
endif()

# Components: the IO + devices + compute capability stack.
if(EFW_BUILD_COMPONENTS AND EFW_BUILD_IO AND EFW_BUILD_DEVICES AND EFW_BUILD_COMPUTE)
    add_library(efw_components INTERFACE)
    target_link_libraries(efw_components INTERFACE efw_io efw_devices efw_compute)
endif()

# Aggregate target used by in-tree tests and examples. Layers form a DAG
# (tools -> devices/compute/logic/io -> core); GNU ld resolves static archives
# in a single pass, so list dependents before dependencies instead of relying
# on --start-group.
list(REVERSE EFW_LAYER_TARGETS)
add_library(efw INTERFACE)
target_link_libraries(efw INTERFACE ${EFW_LAYER_TARGETS})

if(EFW_BUILD_TESTS AND NOT (EFW_BUILD_CORE AND EFW_BUILD_IO AND EFW_BUILD_DEVICES
                            AND EFW_BUILD_COMPUTE AND EFW_BUILD_LOGIC
                            AND EFW_BUILD_TOOLS AND EFW_BUILD_PLATFORM_HOST))
    message(FATAL_ERROR "EFW_BUILD_TESTS requires every EFW layer target")
endif()

# The host test suite exercises every module.  A trimmed feature set would
# compile the guarded implementations away and fail at link time, so reject it
# at configure time with an actionable message.  Trimmed builds use
# -DEFW_BUILD_TESTS=OFF.
if(EFW_BUILD_TESTS)
    foreach(name IN LISTS EFW_USER_CONFIG_SWITCHES)
        if(DEFINED EFW_ENABLE_${name} AND NOT EFW_ENABLE_${name})
            message(FATAL_ERROR
                "EFW_BUILD_TESTS=ON requires EFW_ENABLE_${name}=1; "
                "configure trimmed builds with -DEFW_BUILD_TESTS=OFF")
        endif()
    endforeach()
endif()

if(EFW_BUILD_EXAMPLES)
    add_executable(efw_functional_app_example examples/functional_app.c)
    target_link_libraries(efw_functional_app_example PRIVATE efw)
endif()

if(EFW_BUILD_BENCHMARKS)
    if(NOT (EFW_BUILD_CORE AND EFW_BUILD_COMPUTE AND EFW_BUILD_PLATFORM_HOST))
        message(FATAL_ERROR "EFW_BUILD_BENCHMARKS requires core, compute and platform_host")
    endif()
    foreach(name MODULE SCHEDULER ALGORITHM)
        if(DEFINED EFW_ENABLE_${name} AND NOT EFW_ENABLE_${name})
            message(FATAL_ERROR "EFW_BUILD_BENCHMARKS requires EFW_ENABLE_${name}=1")
        endif()
    endforeach()
    add_executable(efw_bench bench/efw_bench.c)
    target_link_libraries(efw_bench PRIVATE efw)
    target_compile_features(efw_bench PRIVATE c_std_11)
    efw_apply_user_config(efw_bench)
    if(MSVC)
        target_compile_options(efw_bench PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_bench PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
endif()

if(EFW_BUILD_TESTS)
    enable_testing()
    if(EFW_BUILD_EXAMPLES)
        add_test(NAME efw_functional_app_example COMMAND efw_functional_app_example)
    endif()
    find_package(Threads REQUIRED)
    add_executable(efw_smoke_test tests/efw_smoke_test.c)
    target_link_libraries(efw_smoke_test PRIVATE efw)
    target_compile_features(efw_smoke_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_smoke_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_smoke_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_smoke_test COMMAND efw_smoke_test)

    add_executable(efw_lifecycle_test tests/efw_lifecycle_test.c)
    target_link_libraries(efw_lifecycle_test PRIVATE efw)
    target_compile_features(efw_lifecycle_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_lifecycle_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_lifecycle_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_lifecycle_test COMMAND efw_lifecycle_test)

    add_executable(efw_platform_test tests/efw_platform_test.c)
    target_link_libraries(efw_platform_test PRIVATE efw)
    target_compile_features(efw_platform_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_platform_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_platform_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_platform_test COMMAND efw_platform_test)

    add_executable(efw_fault_policy_test tests/efw_fault_policy_test.c)
    target_link_libraries(efw_fault_policy_test PRIVATE efw)
    target_compile_features(efw_fault_policy_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_fault_policy_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_fault_policy_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_fault_policy_test COMMAND efw_fault_policy_test)

    add_executable(efw_boundary_test tests/efw_boundary_test.c)
    target_link_libraries(efw_boundary_test PRIVATE efw)
    target_compile_features(efw_boundary_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_boundary_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_boundary_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_boundary_test COMMAND efw_boundary_test)

    add_executable(efw_scheduler_capacity_test tests/efw_scheduler_capacity_test.c)
    target_link_libraries(efw_scheduler_capacity_test PRIVATE efw)
    target_compile_features(efw_scheduler_capacity_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_scheduler_capacity_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_scheduler_capacity_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_scheduler_capacity_test COMMAND efw_scheduler_capacity_test)

    add_executable(efw_g431_config_profile_test tests/efw_g431_config_profile_test.c)
    target_link_libraries(efw_g431_config_profile_test PRIVATE efw)
    target_compile_definitions(efw_g431_config_profile_test PRIVATE STM32G431xx=1)
    target_compile_features(efw_g431_config_profile_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_g431_config_profile_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_g431_config_profile_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_g431_config_profile_test COMMAND efw_g431_config_profile_test)

    add_executable(efw_handle_test tests/efw_handle_test.c)
    target_link_libraries(efw_handle_test PRIVATE efw)
    target_compile_features(efw_handle_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_handle_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_handle_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_handle_test COMMAND efw_handle_test)

    add_executable(efw_registry_contract_test tests/efw_registry_contract_test.c)
    target_link_libraries(efw_registry_contract_test PRIVATE efw)
    target_compile_features(efw_registry_contract_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_registry_contract_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_registry_contract_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_registry_contract_test COMMAND efw_registry_contract_test)

    add_executable(efw_device_contract_test tests/efw_device_contract_test.c)
    target_link_libraries(efw_device_contract_test PRIVATE efw)
    target_compile_features(efw_device_contract_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_device_contract_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_device_contract_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_device_contract_test COMMAND efw_device_contract_test)

    add_executable(efw_module_state_handle_test tests/efw_module_state_handle_test.c)
    target_link_libraries(efw_module_state_handle_test PRIVATE efw)
    target_compile_features(efw_module_state_handle_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_module_state_handle_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_module_state_handle_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_module_state_handle_test COMMAND efw_module_state_handle_test)

    add_executable(efw_mailbox_test tests/efw_mailbox_test.c)
    target_link_libraries(efw_mailbox_test PRIVATE efw)
    target_compile_features(efw_mailbox_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_mailbox_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_mailbox_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_mailbox_test COMMAND efw_mailbox_test)

    add_executable(efw_spsc_channel_test tests/efw_spsc_channel_test.c)
    target_link_libraries(efw_spsc_channel_test PRIVATE efw Threads::Threads)
    target_compile_features(efw_spsc_channel_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_spsc_channel_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_spsc_channel_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_spsc_channel_test COMMAND efw_spsc_channel_test)

    add_executable(efw_execution_guard_test tests/efw_execution_guard_test.c)
    target_link_libraries(efw_execution_guard_test PRIVATE efw Threads::Threads)
    target_compile_features(efw_execution_guard_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_execution_guard_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_execution_guard_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_execution_guard_test COMMAND efw_execution_guard_test)

    add_executable(efw_algorithm_contract_test tests/efw_algorithm_contract_test.c)
    target_link_libraries(efw_algorithm_contract_test PRIVATE efw)
    target_compile_features(efw_algorithm_contract_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_algorithm_contract_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_algorithm_contract_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_algorithm_contract_test COMMAND efw_algorithm_contract_test)

    add_executable(efw_io_test tests/efw_io_test.c)
    target_link_libraries(efw_io_test PRIVATE efw)
    target_compile_features(efw_io_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_io_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_io_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_io_test COMMAND efw_io_test)

    add_executable(efw_device_multi_io_test tests/efw_device_multi_io_test.c)
    target_link_libraries(efw_device_multi_io_test PRIVATE efw)
    target_include_directories(efw_device_multi_io_test PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/src"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests")
    target_compile_features(efw_device_multi_io_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_device_multi_io_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_device_multi_io_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_device_multi_io_test COMMAND efw_device_multi_io_test)

    # Keil/裸机单编译单元入口的链接完整性检查。
    add_executable(efw_aggregate_smoke tests/efw_aggregate_smoke_test.c
        src/efw_all.c)
    target_include_directories(efw_aggregate_smoke PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/include"
        "${CMAKE_CURRENT_SOURCE_DIR}/src")
    target_compile_features(efw_aggregate_smoke PRIVATE c_std_11)
    efw_apply_user_config(efw_aggregate_smoke)
    if(NOT MSVC)
        target_link_libraries(efw_aggregate_smoke PRIVATE m)
    endif()
    if(MSVC)
        target_compile_options(efw_aggregate_smoke PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_aggregate_smoke PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_aggregate_smoke COMMAND efw_aggregate_smoke)

    add_executable(efw_logic_test tests/efw_logic_test.c)
    target_link_libraries(efw_logic_test PRIVATE efw)
    target_compile_features(efw_logic_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_logic_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_logic_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_logic_test COMMAND efw_logic_test)

    add_executable(efw_app_soak_test tests/efw_app_soak_test.c)
    target_link_libraries(efw_app_soak_test PRIVATE efw)
    target_compile_features(efw_app_soak_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_app_soak_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_app_soak_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_app_soak_test COMMAND efw_app_soak_test)

    add_executable(efw_app_descriptor_test tests/efw_app_descriptor_test.c)
    target_link_libraries(efw_app_descriptor_test PRIVATE efw Threads::Threads)
    target_compile_features(efw_app_descriptor_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_app_descriptor_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_app_descriptor_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_app_descriptor_test COMMAND efw_app_descriptor_test)

    add_executable(efw_execution_owner_test tests/efw_execution_owner_test.c)
    target_link_libraries(efw_execution_owner_test PRIVATE efw)
    target_compile_features(efw_execution_owner_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_execution_owner_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_execution_owner_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_execution_owner_test COMMAND efw_execution_owner_test)

    add_executable(efw_app_execution_test tests/efw_app_execution_test.c)
    target_link_libraries(efw_app_execution_test PRIVATE efw Threads::Threads)
    target_compile_features(efw_app_execution_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_app_execution_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_app_execution_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_app_execution_test COMMAND efw_app_execution_test)

    add_executable(efw_module_execution_test tests/efw_module_execution_test.c)
    target_link_libraries(efw_module_execution_test PRIVATE efw Threads::Threads)
    target_compile_features(efw_module_execution_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_module_execution_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_module_execution_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_module_execution_test COMMAND efw_module_execution_test)

    add_executable(efw_scheduler_long_soak_test tests/efw_scheduler_long_soak_test.c)
    target_link_libraries(efw_scheduler_long_soak_test PRIVATE efw)
    target_compile_features(efw_scheduler_long_soak_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_scheduler_long_soak_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_scheduler_long_soak_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_scheduler_long_soak_test COMMAND efw_scheduler_long_soak_test)

    add_executable(efw_event_long_soak_test tests/efw_event_long_soak_test.c)
    target_link_libraries(efw_event_long_soak_test PRIVATE efw)
    target_compile_features(efw_event_long_soak_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_event_long_soak_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_event_long_soak_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_event_long_soak_test COMMAND efw_event_long_soak_test)

    add_executable(efw_container_contract_test tests/efw_container_contract_test.c)
    target_link_libraries(efw_container_contract_test PRIVATE efw)
    target_compile_features(efw_container_contract_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_container_contract_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_container_contract_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_container_contract_test COMMAND efw_container_contract_test)

    add_executable(efw_pool_test tests/efw_pool_test.c)
    target_link_libraries(efw_pool_test PRIVATE efw)
    target_compile_features(efw_pool_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_pool_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_pool_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_pool_test COMMAND efw_pool_test)

    add_executable(efw_command_test tests/efw_command_test.c)
    target_link_libraries(efw_command_test PRIVATE efw)
    target_compile_features(efw_command_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_command_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_command_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_command_test COMMAND efw_command_test)

    add_executable(efw_host_concurrency_test tests/efw_host_concurrency_test.c)
    target_link_libraries(efw_host_concurrency_test PRIVATE efw Threads::Threads)
    target_compile_features(efw_host_concurrency_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_host_concurrency_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_host_concurrency_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_host_concurrency_test COMMAND efw_host_concurrency_test)

    add_executable(efw_dependency_test tests/efw_dependency_test.c)
    target_link_libraries(efw_dependency_test PRIVATE efw)
    target_compile_features(efw_dependency_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_dependency_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_dependency_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_dependency_test COMMAND efw_dependency_test)

    add_executable(efw_module_workflow_test tests/efw_module_workflow_test.c)
    target_link_libraries(efw_module_workflow_test PRIVATE efw)
    target_compile_features(efw_module_workflow_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_module_workflow_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_module_workflow_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    foreach(scenario schedule failures order)
        add_test(NAME efw_module_workflow_${scenario}
                 COMMAND efw_module_workflow_test ${scenario})
    endforeach()

    add_executable(efw_functional_app_test tests/efw_functional_app_test.c)
    target_link_libraries(efw_functional_app_test PRIVATE efw)
    target_compile_features(efw_functional_app_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_functional_app_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_functional_app_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    foreach(scenario lifecycle configuration failures ownership observability)
        add_test(NAME efw_functional_app_${scenario}
                 COMMAND efw_functional_app_test ${scenario})
    endforeach()

    add_executable(efw_mailbox_concurrency_test tests/efw_mailbox_concurrency_test.c)
    target_link_libraries(efw_mailbox_concurrency_test PRIVATE efw Threads::Threads)
    target_compile_features(efw_mailbox_concurrency_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_mailbox_concurrency_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_mailbox_concurrency_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_mailbox_concurrency_test COMMAND efw_mailbox_concurrency_test)

    add_executable(efw_async_hal_test tests/efw_async_hal_test.c)
    target_link_libraries(efw_async_hal_test PRIVATE efw)
    target_compile_features(efw_async_hal_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_async_hal_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_async_hal_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_async_hal_test COMMAND efw_async_hal_test)

    add_executable(efw_stm32_uart_adapter_test
        tests/efw_stm32_uart_adapter_test.c
        src/hal/hal_adapter_stm32.c)
    target_include_directories(efw_stm32_uart_adapter_test PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/tests")
    target_compile_definitions(efw_stm32_uart_adapter_test PRIVATE
        USE_STM32_HAL=1
        EFW_STM32_HAL_HEADER=\"efw_stm32_hal_fake.h\")
    target_link_libraries(efw_stm32_uart_adapter_test PRIVATE efw)
    target_compile_features(efw_stm32_uart_adapter_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_stm32_uart_adapter_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_stm32_uart_adapter_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_stm32_uart_adapter_test COMMAND efw_stm32_uart_adapter_test)

    add_executable(efw_fuzz_test tests/efw_fuzz_test.c)
    target_link_libraries(efw_fuzz_test PRIVATE efw)
    target_compile_features(efw_fuzz_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_fuzz_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_fuzz_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_fuzz_test COMMAND efw_fuzz_test)

    add_executable(efw_full_link_test tests/efw_full_link_test.c)
    target_include_directories(efw_full_link_test PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
    target_compile_features(efw_full_link_test PRIVATE c_std_11)
    if(EFW_ENABLE_DEBUG_BUILD)
        target_compile_definitions(efw_full_link_test PRIVATE
            EFW_ENABLE_DEBUG=1
            EFW_ENABLE_DEBUG_ASYNC=1
            EFW_ENABLE_DEBUG_FAST=1
            EFW_ENABLE_DEBUG_RUNTIME=1
            EFW_ENABLE_LITETUNE=1)
    endif()
    if(MSVC)
        target_compile_options(efw_full_link_test PRIVATE /W4 /WX)
        target_link_libraries(efw_full_link_test PRIVATE efw)
    else()
        target_compile_options(efw_full_link_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
        if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
            set(EFW_WHOLE_ARCHIVE_TARGETS
                efw_core efw_io efw_devices efw_compute
                efw_logic efw_tools efw_platform_host)
            add_dependencies(efw_full_link_test ${EFW_WHOLE_ARCHIVE_TARGETS})
            set(EFW_WHOLE_ARCHIVE_FILES "")
            foreach(layer ${EFW_WHOLE_ARCHIVE_TARGETS})
                list(APPEND EFW_WHOLE_ARCHIVE_FILES "$<TARGET_FILE:${layer}>")
            endforeach()
            target_link_options(efw_full_link_test PRIVATE
                "-Wl,--whole-archive" ${EFW_WHOLE_ARCHIVE_FILES} "-Wl,--no-whole-archive")
            target_link_libraries(efw_full_link_test PRIVATE m)
        else()
            target_link_libraries(efw_full_link_test PRIVATE efw)
        endif()
    endif()
    add_test(NAME efw_full_link_test COMMAND efw_full_link_test)

    # COBS codec boundaries are independent of the EFW debug build.
    add_executable(efw_litetune_codec_test tests/efw_litetune_codec_test.c)
    target_include_directories(efw_litetune_codec_test PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/include")
    target_compile_features(efw_litetune_codec_test PRIVATE c_std_11)
    if(MSVC)
        target_compile_options(efw_litetune_codec_test PRIVATE /W4 /WX)
    else()
        target_compile_options(efw_litetune_codec_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    add_test(NAME efw_litetune_codec_test COMMAND efw_litetune_codec_test)

    if(EFW_ENABLE_DEBUG_BUILD)
        add_executable(efw_debug_litetune_test tests/efw_debug_litetune_test.c)
        target_link_libraries(efw_debug_litetune_test PRIVATE efw)
        target_compile_definitions(efw_debug_litetune_test PRIVATE
            EFW_ENABLE_DEBUG=1
            EFW_ENABLE_DEBUG_ASYNC=1
            EFW_ENABLE_DEBUG_FAST=1
            EFW_ENABLE_DEBUG_RUNTIME=1
            EFW_ENABLE_LITETUNE=1)
        target_compile_features(efw_debug_litetune_test PRIVATE c_std_11)
        if(MSVC)
            target_compile_options(efw_debug_litetune_test PRIVATE /W4 /WX)
        else()
            target_compile_options(efw_debug_litetune_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
        endif()
        add_test(NAME efw_debug_litetune_test COMMAND efw_debug_litetune_test)
    endif()
endif()
