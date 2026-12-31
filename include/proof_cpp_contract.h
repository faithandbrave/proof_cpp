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

// 書き換える範囲の宣言（フレーム条件）と、ループの停止性の測度。
// `modifies` を書かないと、挙げていない記憶域はこの関数では変わらないことに
// なる。状態を書き換えるメンバ関数をソース内の契約だけで書くときは、これが
// ないとフレーム条件の反例が出る。
// The frame condition -- what the function may write -- and the measure that
// shows a loop terminates. Without `modifies`, nothing outside it changes, so a
// member function that writes to its object draws a frame-condition
// counterexample unless it says so.
#if !defined(modifies)
#  define modifies(...) __attribute__((annotate("modifies:" #__VA_ARGS__)))
#  define decreases(...) __attribute__((annotate("decreases:" #__VA_ARGS__)))
#  define assume(...) __attribute__((annotate("assume:" #__VA_ARGS__)))
#endif

// オブジェクトの状態と、返した参照・イテレータの扱い。`.proof` に書けるものは
// ソース内の契約にも書ける、という対応を保つためのマクロ。
// The state of an object, and how a returned reference or iterator is treated.
// These keep what can be written in a `.proof` file available in the source.
#if !defined(sets)
#  define sets(...) __attribute__((annotate("sets:" #__VA_ARGS__)))
#  define clears(...) __attribute__((annotate("clears:" #__VA_ARGS__)))
#  define derives(...) __attribute__((annotate("derives:" #__VA_ARGS__)))
#  define invalidates(...) __attribute__((annotate("invalidates:" #__VA_ARGS__)))
#  define counts(...) __attribute__((annotate("counts:" #__VA_ARGS__)))
#  define returns_pred(...) __attribute__((annotate("returns_pred:" #__VA_ARGS__)))
#  define throws(...) __attribute__((annotate("throws:" #__VA_ARGS__)))
#  define may_return_null(...) __attribute__((annotate("may_return_null:" #__VA_ARGS__)))
#  define blocking(...) __attribute__((annotate("blocking:" #__VA_ARGS__)))
#  define returns(...) __attribute__((annotate("returns:" #__VA_ARGS__)))
#  define sets_result(...) __attribute__((annotate("sets_result:" #__VA_ARGS__)))
#  define clears_result(...) __attribute__((annotate("clears_result:" #__VA_ARGS__)))
#  define copies(...) __attribute__((annotate("copies:" #__VA_ARGS__)))
#  define swaps(...) __attribute__((annotate("swaps:" #__VA_ARGS__)))
#  define inserts(...) __attribute__((annotate("inserts:" #__VA_ARGS__)))
#  define removes(...) __attribute__((annotate("removes:" #__VA_ARGS__)))
#  define same_range(...) __attribute__((annotate("same_range:" #__VA_ARGS__)))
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
