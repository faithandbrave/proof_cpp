#!/bin/sh
# 値に依存する型のライブラリを、単体で配れるリポジトリとして組み立てる。
#
# ヘッダと、検証器が持っているその知識 (`cirproof/dependent.py`) は、食い違うと
# 利用側が気づけない。片方だけを別リポジトリに写すと、そこから離れていく。だから
# 写しを置かず、配るときにここから組み立てる。
#
#   ./tools/dependent-repo/make.sh [出力先]
#
# 既定の出力先は ../proof_cpp_dependent。公開するのは人が決めることなので、この
# スクリプトはリモートを作らないし push もしない。最後に、その手順を表示する。
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out=${1:-$(cd "$root/.." && pwd)/proof_cpp_dependent}

mkdir -p "$out/include/proof" "$out/tests" "$out/.github/workflows"
cp "$root/include/proof/dependent.hpp" "$out/include/proof/dependent.hpp"
cp "$root/LICENSE" "$out/LICENSE"
cp "$here/README.md.in" "$out/README.md"
cp "$here/README.ja.md.in" "$out/README.ja.md"
cp "$here/standalone.cpp" "$out/tests/standalone.cpp"
cp "$here/ci.yml.in" "$out/.github/workflows/build.yml"

cat > "$out/.gitignore" <<'IGNORE'
build/
*.o
a.out
IGNORE

cat > "$out/CMakeLists.txt" <<'CMAKE'
cmake_minimum_required(VERSION 3.20)
project(proof_cpp_dependent CXX)

add_library(proof_cpp_dependent INTERFACE)
target_include_directories(proof_cpp_dependent INTERFACE
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:include>)
target_compile_features(proof_cpp_dependent INTERFACE cxx_std_17)

enable_testing()
add_executable(standalone tests/standalone.cpp)
target_link_libraries(standalone PRIVATE proof_cpp_dependent)
add_test(NAME standalone COMMAND standalone)

install(DIRECTORY include/ DESTINATION include)
CMAKE

echo "組み立てた: $out"
echo
echo "素のコンパイラで通ることを確かめる:"
echo "  c++ -std=c++17 -I$out/include $out/tests/standalone.cpp -o /tmp/standalone && /tmp/standalone"
echo
echo "公開するときは、この中で:"
echo "  git init && git add -A && git commit -m 'Value-dependent types for C++'"
echo "  gh repo create proof_cpp_dependent --public --source=. --push"
