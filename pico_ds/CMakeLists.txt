cmake_minimum_required(VERSION 3.13)
# PICO_SDK_PATH 환경변수에 pico-sdk 경로 (GitHub Actions 는 워크플로가 받아 둠)
include(pico_sdk_import.cmake)
project(pico_ds C CXX ASM)
set(CMAKE_C_STANDARD 11)
pico_sdk_init()

add_executable(pico_ds main.c usb_descriptors.c)
pico_generate_pio_header(pico_ds ${CMAKE_CURRENT_LIST_DIR}/ds_capture.pio)
target_include_directories(pico_ds PRIVATE ${CMAKE_CURRENT_LIST_DIR})
target_link_libraries(pico_ds PRIVATE pico_stdlib pico_multicore pico_unique_id
                      hardware_pio hardware_dma hardware_irq tinyusb_device tinyusb_board)
pico_add_extra_outputs(pico_ds)
