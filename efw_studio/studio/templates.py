"""生成文件模板（C/H/CMake），全部为纯字符串拼接，不读环境。"""

from __future__ import annotations

from . import STUDIO_VERSION

HAL_CALLBACKS = ("init", "read", "write", "ioctl")
COMM_CALLBACKS = ("open", "close", "send", "recv")
SENSOR_CALLBACKS = ("init", "read")
ACTUATOR_CALLBACKS = ("init", "enable", "disable", "write")


def c_float(value) -> str:
    text = repr(float(value))
    if "e" not in text and "E" not in text and "." not in text:
        text += ".0"
    return text + "f"


def c_value(param: dict):
    """按 catalog 参数类型渲染 C 字面量。"""
    value = param["value"]
    kind = param["type"]
    if kind == "float":
        return c_float(value)
    if kind == "bool":
        return "1u" if value else "0u"
    if kind == "int":
        return f"{int(value)}u"
    return '"%s"' % str(value).replace('"', '\\"')


def file_header(source_hash: str, efw_version: str) -> str:
    return (
        "/* ------------------------------------------------------------------\n"
        " * 本文件由 efw-studio 生成，请勿手工编辑。\n"
        f" * 生成器 : efw-studio {STUDIO_VERSION}\n"
        f" * EFW    : {efw_version}\n"
        f" * 来源   : efw.project.json  sha256:{source_hash}\n"
        " * 重新生成: efw gen\n"
        " * ------------------------------------------------------------------ */\n"
    )


def user_config(define_lines: list[str], source_hash: str, efw_version: str) -> str:
    body = "\n".join(define_lines) if define_lines else "/* 全部取库默认值 */"
    return (
        file_header(source_hash, efw_version)
        + "\n#ifndef EFW_STUDIO_USER_CONFIG_H\n#define EFW_STUDIO_USER_CONFIG_H\n\n"
        + "/* 未列出的项取 efw/include/efw/core/config.h 的默认值。 */\n"
        + body
        + "\n\n#endif /* EFW_STUDIO_USER_CONFIG_H */\n"
    )


def generated_header(handles: list[dict], source_hash: str, efw_version: str) -> str:
    includes = ["#include \"efw/core/common.h\"", "#include \"efw/core/handle.h\""]
    kinds = {item["kind"] for item in handles}
    if "hal" in kinds:
        includes.append("#include \"efw/hal/hal.h\"")
    if "comm" in kinds:
        includes.append("#include \"efw/comm/comm.h\"")
    if "sensor" in kinds:
        includes.append("#include \"efw/device/sensor.h\"")
    if "actuator" in kinds:
        includes.append("#include \"efw/device/actuator.h\"")
    if "algorithm" in kinds:
        includes.append("#include \"efw/algorithm/registry.h\"")

    externs = [
        f"extern {item['handle_type']} {item['handle_name']};" for item in handles
    ]
    return (
        file_header(source_hash, efw_version)
        + "\n#ifndef EFW_GENERATED_H\n#define EFW_GENERATED_H\n\n"
        + "\n".join(includes)
        + "\n\n#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n"
        + ("\n".join(externs) + "\n\n" if externs else "")
        + "/* 清空 handle 缓存，可重复调用。 */\nvoid efw_generated_reset(void);\n\n"
        + "/* 绑定 IO、注册全部实例并解析 handle。 */\nefw_status_t efw_generated_register(void);\n\n"
        + "#ifdef __cplusplus\n}\n#endif\n\n#endif /* EFW_GENERATED_H */\n"
    )


def generated_source(header: str, instances: list[dict], efw_version: str) -> str:
    device_items = [item for item in instances if item["kind_group"] in ("hal", "comm", "sensor", "actuator")]
    include_lines = ['#include "efw_generated.h"', "#include <stddef.h>"]
    if any(item["kind_group"] == "actuator" for item in device_items):
        include_lines.append("#include <string.h>")
    include_lines.extend(f'#include "{name}"' for name in sorted({item["header"] for item in instances}))
    parts = ["\n".join(include_lines) + "\n"]

    parts.append(
        "\n/* 弱符号：用户提供同名强符号即可覆盖缺省实现。 */\n"
        "#if defined(__GNUC__) || defined(__clang__)\n"
        "#define EFW_STUDIO_WEAK __attribute__((weak))\n"
        "#elif defined(__CC_ARM)\n"
        "#define EFW_STUDIO_WEAK __weak\n"
        "#elif defined(__ICCARM__) || defined(__IAR_SYSTEMS_ICC__)\n"
        "#define EFW_STUDIO_WEAK __weak\n"
        "#else\n"
        "/* 未知编译器：退化为强符号，用户重复定义时会链接报错而非静默失效。 */\n"
        "#define EFW_STUDIO_WEAK\n"
        "#endif\n"
    )

    extern_lines = [line for item in device_items for line in item["extern_lines"]]
    if extern_lines:
        parts.append("\n/* ---- 用户实现符号（自然签名） ---- */\n" + "\n".join(extern_lines) + "\n")

    defaults = [item["default_text"] for item in device_items if item["default_text"]]
    if defaults:
        parts.append("\n/* ---- 可选回调的默认实现（弱符号） ---- */\n" + "\n\n".join(defaults) + "\n")

    if device_items:
        ctx_lines = []
        for item in device_items:
            ctx_lines.append(f"static uint8_t {item['id']}_ctx_storage;")
            ctx_lines.append(f"EFW_STUDIO_WEAK void *{item['ctx_symbol']} = &{item['id']}_ctx_storage;")
        parts.append("\n/* ---- 默认 ctx（弱符号，可由用户覆盖） ---- */\n" + "\n".join(ctx_lines) + "\n")

    adapters = [item["adapter_text"] for item in device_items if item["adapter_text"]]
    if adapters:
        parts.append("\n/* ---- 回调适配层（自然签名 → ops 签名） ---- */\n" + "\n\n".join(adapters) + "\n")

    storage = []
    for item in instances:
        if item["kind_group"] == "algorithm":
            storage.extend(item["storage_lines"])
    if storage:
        parts.append("\n/* ---- 算法实例状态 ---- */\n" + "\n".join(storage) + "\n")

    ops = []
    for item in instances:
        ops.append(item["ops_text"])
    parts.append("\n/* ---- 实例 ops ---- */\n" + "\n\n".join(ops) + "\n")

    handle_defs = [
        f"{item['handle_type']} {item['handle_name']};" for item in instances if item.get("handle_name")
    ]
    if handle_defs:
        parts.append("\n/* ---- handle 定义 ---- */\n" + "\n".join(handle_defs) + "\n")

    reset_lines = [f"    {item['handle_name']} = 0;" for item in instances if item.get("handle_name")]
    parts.append(
        "\nvoid efw_generated_reset(void)\n{\n"
        + ("\n".join(reset_lines) + "\n" if reset_lines else "    /* 无实例 */\n")
        + "}\n"
    )

    bind_code = [item["bind_text"] for item in instances if item.get("bind_text")]
    if bind_code:
        parts.append("\n/* ---- IO 绑定 ---- */\n" + "\n".join(bind_code) + "\n")

    phases = [
        ("hal", "efw_hal_register", "HAL"),
        ("comm", "efw_comm_register", "通信"),
        ("sensor", "efw_sensor_register", "传感器"),
        ("actuator", "efw_actuator_register", "执行器"),
        ("algorithm", "efw_algo_register", "算法"),
    ]
    register_lines = ["    efw_status_t status;", "", "    efw_generated_reset();"]
    for group, function, title in phases:
        group_items = [item for item in instances if item["kind_group"] == group]
        if not group_items:
            continue
        register_lines.append(f"\n    /* {title} */")
        for item in group_items:
            if item.get("bind_call"):
                register_lines.append(f"    status = {item['bind_call']}();")
                register_lines.append("    if (status != EFW_OK) return status;")
            register_lines.append(f"    status = {function}(&{item['ops_symbol']});")
            register_lines.append("    if (status != EFW_OK) return status;")

    handle_items = [item for item in instances if item.get("get_handle_call")]
    if handle_items:
        register_lines.append("\n    /* 解析 handle */")
        for item in handle_items:
            register_lines.append(f"    status = {item['get_handle_call']};")
            register_lines.append("    if (status != EFW_OK) return status;")

    register_lines.append("\n    return EFW_OK;")
    parts.append("\nefw_status_t efw_generated_register(void)\n{\n" + "\n".join(register_lines) + "\n}\n")

    return header + "".join(parts)


def app_entry_header(source_hash: str, efw_version: str) -> str:
    return (
        file_header(source_hash, efw_version)
        + "\n#ifndef EFW_APP_ENTRY_H\n#define EFW_APP_ENTRY_H\n\n"
        + "#include \"efw/core/common.h\"\n\n"
        + "#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n"
        + "efw_status_t efw_app_boot(void);\n"
        + "void efw_app_tick(void);\n\n"
        + "#ifdef __cplusplus\n}\n#endif\n\n#endif /* EFW_APP_ENTRY_H */\n"
    )


def app_entry_source(
    source_hash: str,
    efw_version: str,
    runtime: bool,
    modules: dict[str, bool],
    registry_headers: list[str],
    platform_init: str = "efw_platform_host_init",
    platform_header: str = "efw/platform/host.h",
) -> str:
    includes = ["#include \"efw_app_entry.h\"", "#include \"efw_generated.h\"", "#include \"efw/core/init.h\""]
    if runtime:
        includes.append("#include \"efw/app/runtime.h\"")
        includes.append(f'#include "{platform_header}"')
    includes.extend(sorted({f'#include "{name}"' for name in registry_headers}))
    include_text = "\n".join(includes)
    guard = "#if EFW_ENABLE_MODULE && EFW_ENABLE_SCHEDULER"

    init_lines: list[str] = []
    if runtime:
        init_lines.append(f"{guard}")
        init_lines.append(f"    efw_status_t status = efw_app_prepare(&g_efw_app, {platform_init});")
        init_lines.append("#else")
        init_lines.append("    efw_status_t status = efw_init();")
        init_lines.append("#endif")
    else:
        init_lines.append("    efw_status_t status = efw_init();")
    init_lines.append("    if (status != EFW_OK) return status;\n")

    registry_calls = [
        ("hal", "efw_hal_registry_init"),
        ("comm", "efw_comm_registry_init"),
        ("sensor", "efw_sensor_registry_init"),
        ("actuator", "efw_actuator_registry_init"),
        ("algorithm", "efw_algo_registry_init"),
    ]
    for key, function in registry_calls:
        if modules.get(key):
            init_lines.append(f"    status = {function}();")
            init_lines.append("    if (status != EFW_OK) return status;")

    init_lines.append("\n    status = efw_generated_register();")
    init_lines.append("    if (status != EFW_OK) return status;")

    app_state = ""
    if runtime:
        app_state = f"\n{guard}\nstatic efw_app_t g_efw_app;\n#endif\n"

    start_code = f"{guard}\n    return efw_app_start(&g_efw_app);\n#else\n    return EFW_OK;\n#endif" if runtime else "    return EFW_OK;"
    tick_code = (
        f"{guard}\n    if (efw_app_step(&g_efw_app) != EFW_OK) {{\n        return;\n    }}\n#endif\n"
        if runtime
        else ""
    )

    return (
        file_header(source_hash, efw_version)
        + "\n" + include_text + "\n"
        + app_state
        + "\n/* USER CODE BEGIN EFW_INCLUDES */\n/* USER CODE END EFW_INCLUDES */\n"
        + "\nefw_status_t efw_app_boot(void)\n{\n"
        + "\n".join(init_lines)
        + "\n\n    /* USER CODE BEGIN EFW_SETUP */\n    /* USER CODE END EFW_SETUP */\n\n"
        + start_code
        + "\n}\n"
        + "\nvoid efw_app_tick(void)\n{\n"
        + tick_code
        + "    /* USER CODE BEGIN EFW_LOOP */\n    /* USER CODE END EFW_LOOP */\n"
        + "}\n"
    )


def main_source(source_hash: str, efw_version: str) -> str:
    return (
        file_header(source_hash, efw_version)
        + "\n#include \"efw_app_entry.h\"\n\n"
        + "/* USER CODE BEGIN EFW_INCLUDES */\n/* USER CODE END EFW_INCLUDES */\n\n"
        + "int main(void)\n{\n"
        + "    /* USER CODE BEGIN EFW_SETUP */\n    /* USER CODE END EFW_SETUP */\n\n"
        + "    if (efw_app_boot() != EFW_OK) {\n        return 1;\n    }\n"
        + "    for (;;) {\n        efw_app_tick();\n    }\n}\n"
    )


def cmake_lists(sources: list[str], include_dirs: list[str], cross: dict | None = None) -> str:
    source_text = "\n".join(f"    {name}" for name in sources)
    include_text = "\n".join(f"    {name}" for name in include_dirs)
    if cross:
        cpu = f"    -mcpu={cross['core']} -mthumb -mfloat-abi=soft\n"
        return (
            "# 目标构建：arm-none-eabi 裸机，不含厂商 HAL。\n"
            "cmake_minimum_required(VERSION 3.16)\n\n"
            "set(CMAKE_SYSTEM_NAME Generic)\n"
            "set(CMAKE_SYSTEM_PROCESSOR arm)\n"
            "set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)\n\n"
            "project(efw_app C)\n\n"
            "set(CMAKE_C_STANDARD 11)\n"
            "set(CMAKE_C_STANDARD_REQUIRED ON)\n\n"
            f"add_executable(efw_app\n{source_text}\n)\n\n"
            "set_target_properties(efw_app PROPERTIES SUFFIX \".elf\")\n\n"
            f"target_include_directories(efw_app BEFORE PRIVATE\n{include_text}\n)\n\n"
            "target_compile_definitions(efw_app PRIVATE\n"
            "    \"EFW_USER_CONFIG=<efw_user_config.h>\"\n"
            "    EFW_ENABLE_HAL_STM32=0\n"
            ")\n"
            "target_compile_options(efw_app PRIVATE\n"
            + cpu
            + "    -ffunction-sections -fdata-sections -fno-common\n"
            "    -Wall -Wextra -Werror -Os\n"
            ")\n\n"
            "target_link_options(efw_app PRIVATE\n"
            + cpu
            + f"    -T${{CMAKE_CURRENT_SOURCE_DIR}}/{cross['linker']}\n"
            "    -Wl,--gc-sections\n"
            "    -Wl,-Map=${CMAKE_BINARY_DIR}/efw_app.map\n"
            "    --specs=nano.specs --specs=nosys.specs\n"
            "    -Wl,--print-memory-usage\n"
            ")\n\n"
            "add_custom_command(TARGET efw_app POST_BUILD\n"
            "    COMMAND ${CMAKE_OBJCOPY} -O binary $<TARGET_FILE:efw_app>\n"
            "            ${CMAKE_BINARY_DIR}/efw_app.bin\n"
            "    COMMAND ${CMAKE_OBJCOPY} -O ihex $<TARGET_FILE:efw_app>\n"
            "            ${CMAKE_BINARY_DIR}/efw_app.hex\n"
            ")\n"
        )
    return (
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(efw_app C)\n\n"
        "set(CMAKE_C_STANDARD 11)\n"
        "set(CMAKE_C_STANDARD_REQUIRED ON)\n\n"
        f"add_executable(efw_app\n{source_text}\n)\n\n"
        f"target_include_directories(efw_app BEFORE PRIVATE\n{include_text}\n)\n\n"
        "target_compile_definitions(efw_app PRIVATE \"EFW_USER_CONFIG=<efw_user_config.h>\")\n"
        "target_compile_options(efw_app PRIVATE -Wall -Wextra -Werror)\n\n"
        "if(UNIX)\n"
        "    target_link_libraries(efw_app PRIVATE m)\n"
        "endif()\n"
    )


def impl_source(
    kind_group: str,
    component_id: str,
    entry: dict,
    signatures: dict[str, str],
    required: tuple[str, ...],
    optional: tuple[str, ...],
) -> str:
    """用户实现模板：只生成必需槽位的自然签名，首次创建后归用户所有。"""
    bodies = [
        f"{signatures[slot]}\n{{\n{_impl_body(kind_group, slot, entry)}\n}}" for slot in required
    ]
    emit = entry["emit"]
    includes = []
    base_header = emit.get("base_header")
    if base_header and base_header != emit["header"]:
        includes.append(f'#include "{base_header}"')
    includes.append(f'#include "{emit["header"]}"')
    text = (
        "/* 由 efw-studio 首次创建；之后归用户所有，生成器不再覆盖。 */\n"
        "/* ctx 与可选回调由生成器提供弱符号默认实现，需要时自行定义强符号覆盖。 */\n"
        + "\n".join(includes)
        + "\n#include <stddef.h>\n#include <string.h>\n\n"
    )
    if optional:
        text += (
            "/* 可选回调（不实现则使用生成器默认实现）：\n"
            + "".join(f" *   {signatures[slot]};\n" for slot in optional)
            + " */\n\n"
        )
    return text + "\n\n".join(bodies) + "\n"


def _impl_body(kind_group: str, slot: str, entry: dict) -> str:
    data_type = entry["emit"].get("data_type")
    if kind_group == "hal" and slot == "read":
        return (
            "    if (actual != NULL) {\n        *actual = 0u;\n    }\n"
            "    if (buf != NULL && len > 0u) {\n        memset(buf, 0, len);\n    }\n    return EFW_OK;"
        )
    if kind_group == "hal" and slot == "write":
        return (
            "    (void)buf;\n    if (actual != NULL) {\n        *actual = len;\n    }\n    return EFW_OK;"
        )
    if kind_group == "comm" and slot == "send":
        return (
            "    (void)data;\n    if (actual != NULL) {\n        *actual = len;\n    }\n    return EFW_OK;"
        )
    if kind_group == "comm" and slot == "recv":
        return (
            "    if (actual != NULL) {\n        *actual = 0u;\n    }\n"
            "    if (data != NULL && len > 0u) {\n        memset(data, 0, len);\n    }\n    return EFW_OK;"
        )
    if kind_group == "sensor" and slot == "read":
        if data_type:
            return (
                "    if (out == NULL) {\n        return EFW_ERR_INVALID;\n    }\n"
                "    memset(out, 0, sizeof(*out));\n    return EFW_OK;"
            )
        return (
            "    if (values == NULL) {\n        return EFW_ERR_INVALID;\n    }\n"
            "    for (uint16_t i = 0u; i < count; ++i) {\n        values[i] = 0.0f;\n    }\n    return EFW_OK;"
        )
    if kind_group == "actuator" and slot == "write":
        if data_type:
            return "    (void)cmd;\n    return EFW_OK;"
        return "    (void)value;\n    return EFW_OK;"
    return "    return EFW_OK;"


def target_startup(source_hash: str, efw_version: str) -> str:
    """裸机启动：向量表、.data 搬运、.bss 清零、进入 main。"""
    return (
        file_header(source_hash, efw_version)
        + "\n#include <stdint.h>\n\n"
        "extern uint32_t _estack;\n"
        "extern uint32_t _sidata;\n"
        "extern uint32_t _sdata;\n"
        "extern uint32_t _edata;\n"
        "extern uint32_t _sbss;\n"
        "extern uint32_t _ebss;\n"
        "extern void SysTick_Handler(void);\n"
        "extern int main(void);\n\n"
        "void Default_Handler(void)\n{\n    for (;;) {\n    }\n}\n\n"
        "void Reset_Handler(void)\n{\n"
        "    uint32_t *source = &_sidata;\n"
        "    uint32_t *destination = &_sdata;\n\n"
        "    while (destination < &_edata) *destination++ = *source++;\n"
        "    destination = &_sbss;\n"
        "    while (destination < &_ebss) *destination++ = 0u;\n\n"
        "    (void)main();\n"
        "    for (;;) {\n    }\n}\n\n"
        "/* 仅覆盖 16 个内核异常：0 初始栈、1 复位、15 SysTick。 */\n"
        "__attribute__((section(\".isr_vector\"), used))\n"
        "const uintptr_t g_isr_vector[16] = {\n"
        "    (uintptr_t)&_estack,\n"
        "    (uintptr_t)Reset_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)Default_Handler,\n"
        "    (uintptr_t)SysTick_Handler\n"
        "};\n"
    )


def target_linker(source_hash: str, efw_version: str, flash_kb: int, ram_kb: int) -> str:
    return (
        f"/* 本文件由 efw-studio 生成，请勿手工编辑。\n"
        f" * 生成器 : efw-studio {STUDIO_VERSION}\n"
        f" * 来源   : efw.project.json  sha256:{source_hash}\n"
        f" * Flash   : {flash_kb}K @ 0x08000000，RAM: {ram_kb}K @ 0x20000000\n"
        " * 重新生成: efw gen\n"
        " * ---------------------------------------------------------------- */\n"
        "ENTRY(Reset_Handler)\n\n"
        "MEMORY\n{\n"
        f"    FLASH (rx)  : ORIGIN = 0x08000000, LENGTH = {flash_kb}K\n"
        f"    RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = {ram_kb}K\n"
        "}\n\n"
        "SECTIONS\n{\n"
        "    .isr_vector :\n    {\n        . = ALIGN(4);\n"
        "        KEEP(*(.isr_vector))\n        . = ALIGN(4);\n    } > FLASH\n\n"
        "    .text :\n    {\n        . = ALIGN(4);\n        *(.text*)\n"
        "        *(.rodata*)\n        *(.glue_7)\n        *(.glue_7t)\n"
        "        . = ALIGN(4);\n        _etext = .;\n    } > FLASH\n\n"
        "    .ARM.exidx :\n    {\n        . = ALIGN(4);\n"
        "        *(.ARM.exidx*)\n        . = ALIGN(4);\n    } > FLASH\n\n"
        "    .preinit_array :\n    {\n        . = ALIGN(4);\n"
        "        PROVIDE_HIDDEN(__preinit_array_start = .);\n"
        "        KEEP(*(.preinit_array*))\n"
        "        PROVIDE_HIDDEN(__preinit_array_end = .);\n"
        "        . = ALIGN(4);\n    } > FLASH\n\n"
        "    .init_array :\n    {\n        . = ALIGN(4);\n"
        "        PROVIDE_HIDDEN(__init_array_start = .);\n"
        "        KEEP(*(SORT(.init_array.*)))\n        KEEP(*(.init_array*))\n"
        "        PROVIDE_HIDDEN(__init_array_end = .);\n"
        "        . = ALIGN(4);\n    } > FLASH\n\n"
        "    .fini_array :\n    {\n        . = ALIGN(4);\n"
        "        PROVIDE_HIDDEN(__fini_array_start = .);\n"
        "        KEEP(*(SORT(.fini_array.*)))\n        KEEP(*(.fini_array*))\n"
        "        PROVIDE_HIDDEN(__fini_array_end = .);\n"
        "        . = ALIGN(4);\n    } > FLASH\n\n"
        "    .data :\n    {\n"
        "        . = ALIGN(4);\n        _sdata = .;\n        *(.data*)\n"
        "        . = ALIGN(4);\n        _edata = .;\n    } > RAM AT> FLASH\n\n"
        "    _sidata = LOADADDR(.data);\n\n"
        "    .bss :\n    {\n        . = ALIGN(4);\n        _sbss = .;\n"
        "        *(.bss*)\n        *(COMMON)\n        . = ALIGN(4);\n        _ebss = .;\n    } > RAM\n\n"
        "    .noinit (NOLOAD) :\n    {\n        . = ALIGN(4);\n        _snoinit = .;\n"
        "        *(.noinit*)\n        . = ALIGN(4);\n        _enoinit = .;\n    } > RAM\n\n"
        "    . = ALIGN(8);\n    _end = .;\n    PROVIDE(end = _end);\n"
        "    _estack = ORIGIN(RAM) + LENGTH(RAM);\n\n"
        "    /DISCARD/ :\n    {\n        *(.note.GNU-stack)\n    }\n}\n\n"
        "ASSERT(_estack > _ebss, \"RAM overflow\")\n"
    )


def target_platform_header(source_hash: str, efw_version: str) -> str:
    return (
        file_header(source_hash, efw_version)
        + "\n#ifndef EFW_TARGET_PLATFORM_H\n#define EFW_TARGET_PLATFORM_H\n\n"
        "#include \"efw/core/common.h\"\n\n"
        "#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n"
        "/* 裸机目标平台的默认实现：SysTick 1ms 计时 + PRIMASK 临界区。 */\n"
        "efw_status_t efw_platform_bare_init(void);\n\n"
        "#ifdef __cplusplus\n}\n#endif\n\n#endif /* EFW_TARGET_PLATFORM_H */\n"
    )


def target_platform_source(source_hash: str, efw_version: str) -> str:
    return (
        file_header(source_hash, efw_version)
        + "\n#include \"efw_target_platform.h\"\n\n"
        "#include \"efw/platform/platform.h\"\n\n"
        "/* 目标构建不含厂商时钟配置；板级可在编译定义里覆盖实测主频。 */\n"
        "#ifndef EFW_STUDIO_CPU_HZ\n"
        "#define EFW_STUDIO_CPU_HZ 8000000u\n"
        "#endif\n\n"
        "#define EFW_STUDIO_SYSTICK_LOAD ((EFW_STUDIO_CPU_HZ / 1000u) - 1u)\n\n"
        "#define EFW_STUDIO_SYST_CSR (*(volatile uint32_t *)0xE000E010u)\n"
        "#define EFW_STUDIO_SYST_RVR (*(volatile uint32_t *)0xE000E014u)\n"
        "#define EFW_STUDIO_SYST_CVR (*(volatile uint32_t *)0xE000E018u)\n\n"
        "static volatile uint32_t g_target_ms;\n\n"
        "void SysTick_Handler(void)\n{\n    ++g_target_ms;\n}\n\n"
        "static uint32_t target_time_ms(void *user)\n{\n"
        "    (void)user;\n    return g_target_ms;\n}\n\n"
        "static uint32_t target_time_us(void *user)\n{\n"
        "    uint32_t load = EFW_STUDIO_SYST_RVR;\n"
        "    uint32_t value = EFW_STUDIO_SYST_CVR;\n\n"
        "    (void)user;\n"
        "    if (load == 0u || value > load) {\n        return g_target_ms * 1000u;\n    }\n"
        "    return (g_target_ms * 1000u) +\n"
        "           ((load - value) / (EFW_STUDIO_CPU_HZ / 1000000u));\n}\n\n"
        "static efw_platform_critical_state_t target_critical_enter(void *user)\n{\n"
        "    uint32_t state;\n\n"
        "    (void)user;\n"
        "    __asm volatile(\"mrs %0, primask\" : \"=r\"(state) :: \"memory\");\n"
        "    __asm volatile(\"cpsid i\" ::: \"memory\");\n"
        "    return state;\n}\n\n"
        "static void target_critical_exit(void *user, efw_platform_critical_state_t state)\n{\n"
        "    (void)user;\n"
        "    __asm volatile(\"msr primask, %0\" :: \"r\"(state) : \"memory\");\n}\n\n"
        "static void target_memory_barrier(void *user)\n{\n"
        "    (void)user;\n"
        "    __asm volatile(\"dmb\" ::: \"memory\");\n}\n\n"
        "static bool target_in_isr(void *user)\n{\n"
        "    uint32_t ipsr;\n\n"
        "    (void)user;\n"
        "    __asm volatile(\"mrs %0, ipsr\" : \"=r\"(ipsr));\n"
        "    return ipsr != 0u;\n}\n\n"
        "static const efw_platform_ops_t g_target_ops = {\n"
        "    target_time_ms,\n"
        "    target_time_us,\n"
        "    target_critical_enter,\n"
        "    target_critical_exit,\n"
        "    target_memory_barrier,\n"
        "    target_in_isr,\n"
        "    0,\n"
        "    0,\n"
        "    0,\n"
        "    0u\n"
        "};\n\n"
        "efw_status_t efw_platform_bare_init(void)\n{\n"
        "    efw_status_t status;\n\n"
        "    EFW_STUDIO_SYST_RVR = EFW_STUDIO_SYSTICK_LOAD;\n"
        "    EFW_STUDIO_SYST_CVR = 0u;\n"
        "    EFW_STUDIO_SYST_CSR = 7u;\n"
        "    g_target_ms = 0u;\n\n"
        "    status = efw_platform_init(&g_target_ops);\n"
        "    if (status != EFW_OK) {\n        EFW_STUDIO_SYST_CSR = 0u;\n    }\n"
        "    return status;\n}\n"
    )
