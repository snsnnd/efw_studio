# 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。
cmake_minimum_required(VERSION 3.13)
project(blink_demo C)
add_executable(blink_demo
    ${CMAKE_CURRENT_SOURCE_DIR}/../board/gpio.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../src/util/math.c
    ${CMAKE_CURRENT_SOURCE_DIR}/main.c
)
target_include_directories(blink_demo PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
    ${CMAKE_CURRENT_SOURCE_DIR}/../board
)
