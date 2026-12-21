# ビルド時に証明を走らせる例 / Running the proofs as part of a build

`proof_cpp` をビルドの一部として走らせる。契約を満たさない関数があるとビルドが
そこで止まるので、証明していないコードが成果物に入らない。

Runs `proof_cpp` as part of the build. A function that fails its contract stops
the build, so unproved code does not reach the artifact.

```sh
cmake -S . -B build -DPROOF_CPP_ROOT=/path/to/proof_cpp
cmake --build build
```

ClangIR 入りの clang は `PROOF_CPP_CLANG` 環境変数か `-DPROOF_CPP_CLANG=...` で
渡す。検証にしか使わないので、プロジェクトをビルドするコンパイラとは別でよい。

The clang with ClangIR is passed through the `PROOF_CPP_CLANG` environment
variable or `-DPROOF_CPP_CLANG=...`. It is used only for verification and need
not be the compiler the project builds with.

## 構成 / What is here

| ファイル | 役割 |
|----------|------|
| [`cmake/ProofCpp.cmake`](cmake/ProofCpp.cmake) | `proof_cpp_verify()` を定義する。これだけを自分のプロジェクトへ持っていけばよい |
| [`CMakeLists.txt`](CMakeLists.txt) | 2 つのターゲットに検証を結びつけている |
| [`src/clamp.cpp`](src/clamp.cpp) / [`src/clamp.proof`](src/clamp.proof) | 戻り値が範囲に収まることを証明する |
| [`src/buffer.cpp`](src/buffer.cpp) / [`src/buffer.proof`](src/buffer.proof) | 範囲外に書かないこと、止まること、全要素がゼロになることを証明する |
| [`src/main.cpp`](src/main.cpp) | 契約を書いていない。未定義動作だけを検査する (`ALL`) |

## 使い方 / How to use it

```cmake
list(APPEND CMAKE_MODULE_PATH ${CMAKE_CURRENT_SOURCE_DIR}/cmake)
include(ProofCpp)

add_library(geometry src/clamp.cpp src/buffer.cpp)
target_include_directories(geometry PUBLIC include)

proof_cpp_verify(geometry
    SOURCES
        ${CMAKE_CURRENT_SOURCE_DIR}/src/clamp.cpp
        ${CMAKE_CURRENT_SOURCE_DIR}/src/buffer.cpp)
```

`proof_cpp_verify(<target> SOURCES <src>...)` は、ソースごとに検証を走らせる
カスタムコマンドを作り、ターゲットがそれに依存するようにする。
ソースと同名の `.proof` も依存に入るので、契約を直せば検証し直される。
インクルードパスはターゲットの設定から拾う。

`proof_cpp_verify(<target> SOURCES <src>...)` creates a custom command per
source and makes the target depend on it. A `.proof` of the same name is a
dependency too, so editing a contract re-runs the verification. Include paths
are taken from the target's settings.

| 引数 | 意味 |
|------|------|
| `ALL` | 契約の無い関数も、未定義動作だけは検査する |
| `STD <std>` | 言語バージョン。既定はターゲットの `CXX_STANDARD` |
| `INCLUDES <dir>...` | ターゲットの設定から辿れないインクルードパス |
| `ARGS <arg>...` | 検証器へそのまま渡す引数（`--timeout` など） |

## 検証が通らないとき / When a proof fails

契約を満たさない関数があると、反例つきでビルドが止まる。

A function that fails its contract stops the build, with a counterexample.

```
[ 12%] 証明中 / proving src/clamp.cpp
  [反例] 事後条件
         事後条件 `result ≡ hi`
         反例: hi = 131072, v = -1
  → 証明できなかった
make[2]: *** [proof/clamp.verified] Error 1
```
