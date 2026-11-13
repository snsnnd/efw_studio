# 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。
cmake_minimum_required(VERSION 3.13)
project(component_binding_demo C)
add_executable(component_binding_demo
    ${CMAKE_CURRENT_SOURCE_DIR}/../src/components.c
    ${CMAKE_CURRENT_SOURCE_DIR}/main.c
)
target_include_directories(component_binding_demo PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
    ${CMAKE_CURRENT_SOURCE_DIR}/../board
)
