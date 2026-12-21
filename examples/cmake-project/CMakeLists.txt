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
# インストールできるライブラリの普通の書き方。ビルド中のパスとインストール後の
# パスを分けて書く。
# The usual spelling for an installable library: the build tree's path and the
# installed path are written separately.
target_include_directories(geometry PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:include>)
# ソース内に契約を書くなら、プロジェクト本体のビルドにもヘッダが要る。
# Contracts written in the source need the header in the project's own build.
target_link_libraries(geometry PUBLIC proof_cpp::contract)

# ライブラリをビルドする前に、両方のソースを検証する。
# Both sources are verified before the library is built.
proof_cpp_verify(geometry
    SOURCES
        ${CMAKE_CURRENT_SOURCE_DIR}/src/clamp.cpp
        ${CMAKE_CURRENT_SOURCE_DIR}/src/buffer.cpp
    HEADERS ${CMAKE_CURRENT_SOURCE_DIR}/include/geometry.h)

add_executable(app src/main.cpp)
target_link_libraries(app PRIVATE geometry)

# 契約を書いていないソースも、未定義動作だけは検査する。呼び先の契約は別の
# 翻訳単位にあるので、その `.proof` を SPECS で渡す。渡さないと、呼び出しは
# 「外部関数」として素通りし、事前条件が義務にならない。
# A source without contracts is still checked for undefined behaviour. The
# callees' contracts live in other translation units, so their `.proof` files
# are passed through SPECS; without them the calls pass as external functions
# and their preconditions never become obligations.
proof_cpp_verify(app ALL
    SOURCES ${CMAKE_CURRENT_SOURCE_DIR}/src/main.cpp
    HEADERS ${CMAKE_CURRENT_SOURCE_DIR}/include/geometry.h
    SPECS
        ${CMAKE_CURRENT_SOURCE_DIR}/src/clamp.proof
        ${CMAKE_CURRENT_SOURCE_DIR}/src/buffer.proof)
