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

// 資源の取得と解放。C++ の契約にはない拡張で、ミューテックスの解放忘れ、
// ロック順序の逆転、記憶域の解放忘れや二重解放を検査するために使う。
// Acquiring and releasing resources: an extension that C++ contracts do not
// have, used to check forgotten releases, inverted lock order, memory leaks and
// double frees.
#if !defined(acquires)
#  define acquires(...) __attribute__((annotate("acquires:" #__VA_ARGS__)))
#  define releases(...) __attribute__((annotate("releases:" #__VA_ARGS__)))
#  define allocates(...) __attribute__((annotate("allocates:" #__VA_ARGS__)))
#  define frees(...) __attribute__((annotate("frees:" #__VA_ARGS__)))
#endif

// 共有データを守るロックの指定。変数に付ける。
#if !defined(guarded_by)
#  define guarded_by(...) __attribute__((annotate("guarded_by:" #__VA_ARGS__)))
#endif

// RAII のガードが資源を握ることの宣言。デストラクタ側は releases(owned) や
// frees(owned) と書く。
// Declares that an RAII guard takes ownership of a resource. The destructor
// side is written as releases(owned) or frees(owned).
#if !defined(owns)
#  define owns(...) __attribute__((annotate("owns:" #__VA_ARGS__)))
#endif

// 本体の途中に置く表明と仮定。
//
// C++26 の `contract_assert` は文であって属性ではないため、上の pre / post と
// 同じ形では表現できない。代わりに本体を持たない関数として宣言しておくと、
// 呼び出しが ClangIR に `cir.call` として残り、検証器がそれを横取りする。
// 引数はその時点までに記号実行された値なので、仕様の構文解析を通さずに使える。
//
// An assertion or an assumption placed inside a body.
//
// C++26's contract_assert is a statement, not an attribute, so it cannot be
// written in the pre/post form above. Declaring a function without a body
// instead leaves the call in ClangIR, where the verifier intercepts it. Its
// argument is a value the verifier has already executed, so no parsing of the
// specification language is involved.
//
// proof_assert: 証明義務になる。成り立たないパスがあれば反例を出す。
//               Becomes an obligation; a path where it fails is a counterexample.
// proof_assume: 仮定として使い、検証はしない。報告には信頼の置きどころとして残る。
//               Assumed, not verified; the report names it as where trust is placed.
#if !defined(proof_assert)
extern "C" {
void proof_assert(bool);
void proof_assume(bool);
}
#endif
