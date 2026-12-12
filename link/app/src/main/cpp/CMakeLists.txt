cmake_minimum_required(VERSION 3.22.1)
project(questgunlink LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# OpenXR 載入器來自 Gradle 相依的 AAR（org.khronos.openxr:openxr_loader_for_android），透過 prefab 提供給 CMake
find_package(OpenXR REQUIRED CONFIG)

# NativeActivity 的膠水程式碼，隨 NDK 提供
add_library(native_app_glue STATIC
    ${ANDROID_NDK}/sources/android/native_app_glue/android_native_app_glue.c)
target_include_directories(native_app_glue PUBLIC
    ${ANDROID_NDK}/sources/android/native_app_glue)
# 沒有這一行，連結器會把 ANativeActivity_onCreate 當成沒用到而丟掉，程式一啟動就閃退
set(CMAKE_SHARED_LINKER_FLAGS "${CMAKE_SHARED_LINKER_FLAGS} -u ANativeActivity_onCreate")

add_library(questgunlink SHARED main.cpp)
target_compile_options(questgunlink PRIVATE -Wall -Wextra -Wno-missing-field-initializers)
target_link_libraries(questgunlink PRIVATE
    native_app_glue
    OpenXR::openxr_loader
    android
    log
    EGL)
