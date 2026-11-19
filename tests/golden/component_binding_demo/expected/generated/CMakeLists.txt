cmake_minimum_required(VERSION 3.16)
project(component_binding_demo LANGUAGES C)

set(EFW_ROOT "" CACHE PATH "EFW runtime root")
if(NOT EFW_ROOT)
  foreach(candidate
      "${CMAKE_CURRENT_SOURCE_DIR}/../efw"
      "${CMAKE_CURRENT_SOURCE_DIR}/../../efw"
      "$ENV{EFW_ROOT}")
    if(EXISTS "${candidate}/include/efw/efw.h")
      set(EFW_ROOT "${candidate}")
      break()
    endif()
  endforeach()
endif()
if(NOT EXISTS "${EFW_ROOT}/include/efw/efw.h")
  message(FATAL_ERROR "找不到 EFW_ROOT；请通过 -DEFW_ROOT=<path> 指定 efw 目录")
endif()

set(PROJECT_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/..")
add_executable(component_binding_demo
  "${CMAKE_CURRENT_SOURCE_DIR}/efw_app.c"
  "${CMAKE_CURRENT_SOURCE_DIR}/efw_slots.c"
  "${CMAKE_CURRENT_SOURCE_DIR}/efw_host_main.c"
  "${EFW_ROOT}/src/efw_all.c"
  "${EFW_ROOT}/src/platform/host.c"
  "${PROJECT_ROOT}/src/components.c"
)
target_include_directories(component_binding_demo PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}"
  "${PROJECT_ROOT}"
  "${EFW_ROOT}/include"
  "${EFW_ROOT}/src"
)
target_compile_features(component_binding_demo PRIVATE c_std_11)
target_compile_definitions(component_binding_demo PRIVATE EFW_HOST_TICK_MS=1u)
target_link_libraries(component_binding_demo PRIVATE m)
set_target_properties(component_binding_demo PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
