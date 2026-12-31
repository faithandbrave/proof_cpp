// 値に依存する型（精製型と依存対）のライブラリ。
//
// C++ の型は実行時の値に依存できない。テンプレート実引数に書けるのは定数だけな
// ので、`Vec n` のように長さを型に持つ依存型を、言語の型としては作れない。
// しかし「値がこの範囲に入っている」「この添字はこの長さより小さい」という値への
// 依存は、型の不変条件として持たせられる。それが精製型 (refinement type) であり、
// ここで提供するのはその形である。
//
// 証明器はこのライブラリを知っている（`cirproof/dependent.py`）。実体化された
// `proof::ranged<int, 0, 100>` や `proof::fin<4>` を翻訳単位の中に見つけると、
// その不変条件とメンバ関数の契約を自分で組み立てて検証に使う。利用側は契約を
// 1 行も書かずに、型が持っている範囲の知識を受け取れる。
//
// 型ごとの役割:
//   ranged<T, Lo, Hi>  値が [Lo, Hi] に入っている整数。桁あふれの事前条件を型へ移す
//   fin<N>             N 未満の添字。依存型理論の Fin N に当たる
//   vec<T, N>          長さ N の配列。`at(fin<N>)` は境界検査が要らない
//   sized<T>           長さを実行時に持つ領域。依存対 (Σ 型) に当たる
//
// A library of value-dependent types: refinement types and a dependent pair.
// A C++ type cannot depend on a runtime value - only constants may appear as
// template arguments - so a length-indexed type is out of reach as a language
// type. Dependence on a value can still be carried as the invariant of a type,
// which is what a refinement type is and what this header provides. The
// verifier knows this library (see `cirproof/dependent.py`): finding an
// instantiation in the translation unit, it builds the invariants and the
// contracts of the members itself, so a caller receives what the type knows
// without writing a line of contract.
#pragma once

#include <cstddef>

namespace proof {

// --- 精製型: 値の範囲を型に持つ整数 ----------------------------------------
//
// `ranged<int, 0, 100>` は「0 以上 100 以下の int」である。範囲は型の不変条件
// として持つので、構築のときに一度だけ確かめれば、以後は範囲内であることを
// 事前条件に書かずに使える。
//
// A refinement type: an integer carrying its range in its type. The range is
// the invariant of the type, checked once at construction, so later uses need
// no precondition of their own.
template <class T, T Lo, T Hi>
class ranged {
public:
    static_assert(Lo <= Hi, "空の範囲は型として意味を持たない / an empty range is not a type");

    using value_type = T;

    // 範囲に入っていることが構築の事前条件になる。ここが、値への依存を型へ
    // 渡す唯一の場所である。
    // Being in range is the precondition of construction: the one place where
    // the dependence on a value passes into the type.
    explicit ranged(T v) : v_(v) {}

    T get() const { return v_; }

    // 足した結果も同じ型に収まることが事前条件になる。収まらない足し算は
    // 呼び出し側で止まるので、ここでは桁あふれも範囲外も起きない。
    // Staying in the same type is the precondition of addition; one that would
    // not is stopped at the call site, so neither overflow nor a value out of
    // range can happen here.
    void add(T delta) { v_ = v_ + delta; }

    // 範囲の下限・上限は型から読めるので、実行時の検査には使わない。
    static constexpr T lowest() { return Lo; }
    static constexpr T highest() { return Hi; }

    T v_;
};

// --- 依存型理論の Fin N: N 未満の添字 --------------------------------------
//
// `fin<4>` は「0 以上 4 未満」の添字である。添字が範囲内であることを型が持つの
// で、これを受け取る側は境界検査をしなくてよい。依存型が実際に検査を消す形は、
// このライブラリではここに出る。
//
// Fin N from dependent type theory: an index below N. The type carries that the
// index is in range, so whoever takes one needs no bound check - the one place
// in this library where a dependent type actually removes a check.
template <std::size_t N>
class fin {
public:
    static_assert(N > 0, "空の範囲に添字は無い / there is no index into an empty range");

    explicit fin(std::size_t i) : i_(i) {}

    std::size_t get() const { return i_; }

    static constexpr std::size_t bound() { return N; }

    std::size_t i_;
};

// --- 長さを型に持つ配列 -----------------------------------------------------
//
// `at` が `fin<N>` を受け取るので、事前条件が要らない。添字が範囲内であること
// は、呼び出し側が `fin<N>` を作った時点で済んでいる。
//
// A length-indexed array. `at` takes a `fin<N>`, so it needs no precondition:
// the index was shown to be in range when the caller built the `fin<N>`.
template <class T, std::size_t N>
class vec {
public:
    static_assert(N > 0, "長さ 0 の配列は扱わない / a zero-length array is out of scope");

    T at(fin<N> i) const { return data_[i.i_]; }

    void put(fin<N> i, T v) { data_[i.i_] = v; }

    static constexpr std::size_t size() { return N; }

    T data_[N];
};

// --- 依存対 (Σ 型): 長さと、その長さの領域の組 -------------------------------
//
// 長さが実行時に決まるので、型には書けない。構造体として対にし、「`data_` が指す
// 領域は `n_` 要素ある」を型の不変条件として持つ。依存型理論の Σ(n : nat). Vec n
// に当たるものを、C++ の構造体と不変条件で書いた形である。
//
// A dependent pair: a length and a region of that length. The length is known
// only at run time, so it cannot sit in the type; the pair is a struct whose
// invariant says that `data_` points at `n_` elements. This is Σ(n : nat).Vec n
// written as a C++ struct with an invariant.
template <class T>
class sized {
public:
    sized(T* data, std::size_t n) : data_(data), n_(n) {}

    std::size_t size() const { return n_; }

    // 添字が長さ未満であることが事前条件になる。長さが型に無いぶん、ここで払う。
    // The index being below the length is the precondition: what the type does
    // not carry is paid for here.
    T at(std::size_t i) const { return data_[i]; }

    void put(std::size_t i, T v) { data_[i] = v; }

    T* data_;
    std::size_t n_;
};

// --- 0 でないことを型に持つ値 ------------------------------------------
//
// 除数として渡すところで「0 でない」を書かずに済む。0 による除算は未定義動作
// なので（[expr.mul]/4）、割るたびに確かめるか、型に持たせるかのどちらかになる。
//
// A value carrying that it is not zero, so a divisor needs no condition written
// at the division. Division by zero is undefined ([expr.mul]/4), so the choice
// is between checking at every division and carrying it in the type.
template <class T>
class nonzero {
public:
    explicit nonzero(T v) : v_(v) {}

    T get() const { return v_; }

    T v_;
};

// --- null でないことを型に持つポインタ ------------------------------------
//
// 受け取る側が null を確かめなくてよい。確かめる場所は、このポインタを作る
// ところ 1 か所になる。
//
// A pointer carrying that it is not null: whoever takes one does not check,
// and the one place that checks is where the pointer is built.
template <class T>
class not_null {
public:
    explicit not_null(T* p) : p_(p) {}

    T* get() const { return p_; }

    // 参照を外す。事前条件が要らないのは、null でないことを型が持つからである。
    // Dereferencing needs no precondition: the type carries that it is not null.
    T deref() const { return *p_; }

    T* p_;
};

// --- 空でないことを型に持つ列 ----------------------------------------------
//
// 「空でないリスト」を、連続した領域として持つ形である。先頭と末尾を取る操作に
// 事前条件が要らなくなる。末尾は `n_ - 1` で、`n_` が符号なしなので、空だと
// 下あふれして巨大な添字になる。空でないことを型に持てば、それも起きない。
//
// 再帰的なデータ構造そのもの（本当の連結リスト）は、この論理では量化できない。
// 構造についての帰納法が要るからである。空でない列としてできるのは、連続した
// 領域についてのここまでである。
//
// A non-empty list, carried as a contiguous region: taking the first or the
// last element needs no precondition. The last one is at `n_ - 1`, and `n_` is
// unsigned, so an empty region would wrap round to a huge index - which
// carrying non-emptiness in the type also rules out. A recursive data structure
// as such - a real linked list - cannot be quantified over in this logic, since
// that needs induction over structure; a contiguous region is as far as a
// non-empty sequence goes here.
template <class T>
class non_empty {
public:
    non_empty(T* data, std::size_t n) : data_(data), n_(n) {}

    std::size_t size() const { return n_; }

    // 先頭と末尾。どちらも事前条件が要らない。
    // The first and the last element, neither needing a precondition.
    T front() const { return data_[0]; }
    T back() const { return data_[n_ - 1]; }

    // 任意の位置。長さは型に無いので、ここは事前条件で払う。
    // Any position: the length is not in the type, so this is paid for as a
    // precondition.
    T at(std::size_t i) const { return data_[i]; }

    T* data_;
    std::size_t n_;
};

}  // namespace proof
