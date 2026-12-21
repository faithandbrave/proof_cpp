# ビルド時に証明を走らせるプロジェクトの例。
# A project that runs the proofs as part of its build.
#
#   cmake -S . -B build -DPROOF_CPP_ROOT=/path/to/proof_cpp
#   cmake --build build
#
# 契約を満たさないコードがあると、ビルドがそこで止まる。
# A function that fails its contract stops the build.

cmake_minimum_required(VERSION 3.20)
project(proof_cpp_example CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

list(APPEND CMAKE_MODULE_PATH ${CMAKE_CURRENT_SOURCE_DIR}/cmake)
include(ProofCpp)

add_library(geometry src/clamp.cpp src/buffer.cpp)
target_include_directories(geometry PUBLIC include)

# ライブラリをビルドする前に、両方のソースを検証する。
# Both sources are verified before the library is built.
proof_cpp_verify(geometry
    SOURCES
        ${CMAKE_CURRENT_SOURCE_DIR}/src/clamp.cpp
        ${CMAKE_CURRENT_SOURCE_DIR}/src/buffer.cpp)

add_executable(app src/main.cpp)
target_link_libraries(app PRIVATE geometry)

# 契約を書いていないソースも、未定義動作だけは検査する。
# A source without contracts is still checked for undefined behaviour.
proof_cpp_verify(app ALL
    SOURCES ${CMAKE_CURRENT_SOURCE_DIR}/src/main.cpp)
