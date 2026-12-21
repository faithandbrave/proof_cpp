// C++26 の契約プログラミング (P2900R14) に寄せた記法を、Clang が同機能を実装する
// までのあいだ使うためのヘッダ。
//
// Clang は P2900R14 を未実装 (clang/www/cxx_status.html で "No") なので、
// `pre` / `post` / `invariant` を annotate 属性へ展開し、ClangIR に
// `#cir.annotation<"pre:...">` として残す。検証器はこれを契約として読む。
// Clang が契約を実装したら、この分岐を言語機能側へ切り替えればよい。
#pragma once

#if defined(__cpp_contracts)
#  define PROOF_CPP_NATIVE_CONTRACTS 1
#else
#  define PROOF_CPP_NATIVE_CONTRACTS 0
#  define pre(...) __attribute__((annotate("pre:" #__VA_ARGS__)))
#  define post(...) __attribute__((annotate("post:" #__VA_ARGS__)))
#  define invariant(...) __attribute__((annotate("invariant:" #__VA_ARGS__)))
#endif

// ロックの取得と解放。C++ の契約にはない拡張で、ミューテックスの解放忘れと
// ロック順序の逆転を検査するために使う。
#if !defined(acquires)
#  define acquires(...) __attribute__((annotate("acquires:" #__VA_ARGS__)))
#  define releases(...) __attribute__((annotate("releases:" #__VA_ARGS__)))
#endif

// 共有データを守るロックの指定。変数に付ける。
#if !defined(guarded_by)
#  define guarded_by(...) __attribute__((annotate("guarded_by:" #__VA_ARGS__)))
#endif
