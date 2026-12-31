// 例外を投げないと宣言した関数から、例外が出ていかないこと。
// That no exception escapes a function declared not to throw.
//
// std::optional::value は値を持たないときに例外を投げ、std::vector::at は範囲外の
// ときに投げる。どちらも規格が定めた動作であって未定義動作ではないが、投げない
// と宣言した関数の中で飛べば std::terminate が呼ばれる。
// std::optional::value throws when no value is held, and std::vector::at throws
// out of range. Both are prescribed by the standard rather than undefined
// behaviour, but an exception escaping a function declared not to throw calls
// std::terminate.
#include <optional>
#include <vector>
#include <cstddef>
#include <cstdlib>
#include <stdexcept>

// 投げないと宣言しているのに、判定せずに value を呼んでいる。
// Declared not to throw, yet calls value without checking.
int unchecked_value(std::optional<int> o) noexcept
{
    return o.value();
}

// 判定してから呼んでいるので、例外は飛ばない。
// Checks first, so no exception is thrown.
int checked_value(std::optional<int> o) noexcept
{
    if (o.has_value()) {
        return o.value();
    }
    return 0;
}

// try で囲んでいるので、関数の外へは出ていかない。
// Wrapped in try, so nothing escapes the function.
int caught_value(std::optional<int> o) noexcept
{
    try {
        return o.value();
    } catch (...) {
        return 0;
    }
}

// at は範囲外で投げる。
// at throws out of range.
int unchecked_at(std::vector<int>& v, std::size_t i) noexcept
{
    return v.at(i);
}

// 範囲を確かめてから呼んでいる。
// Checks the range first.
int checked_at(std::vector<int>& v, std::size_t i) noexcept
{
    if (i < v.size()) {
        return v.at(i);
    }
    return 0;
}

// catch 節の中も検証する。例外がどの時点で飛んだかは分からないので、try の本体
// が書き換える記憶域を未知に戻してから入る。ここでは `r` がそれにあたる。
// The body of a catch clause is verified too. Where in the try the throw came
// from is unknown, so the storage the try body writes is returned to an unknown
// value before entering it; here that is `r`.
int recovered(std::optional<int> o) noexcept
{
    int r = -1;
    try {
        o.value();
        r = 1;
    } catch (...) {
        r = 0;
    }
    return r;
}

// catch 節の中の未定義動作も捕まる。
// Undefined behaviour inside a catch clause is caught as well.
int divide_in_catch(std::optional<int> o, int d) noexcept
{
    try {
        return o.value() / d;
    } catch (...) {
        return 100 / d;
    }
}

// 例外が飛ぶ経路でも、確保したものを手放したかは問われる。巻き戻しでは
// `free` は呼ばれないので、確保したまま `throw` に達すれば漏れる。報告が指すのは
// `return` ではなく、抜けた場所である `throw` のほうになる。
// Whether what was acquired has been released is asked on a throwing path as
// well: unwinding does not call `free`, so reaching a `throw` while still
// holding it leaks. What the report points at is the `throw` it left through,
// not a `return`.
int leak_on_throw(std::size_t n, int flag)
{
    int* p = (int*)std::malloc(n * sizeof(int));
    if (p == nullptr) {
        return -1;
    }
    if (flag < 0) {
        throw std::runtime_error("bad");
    }
    std::free(p);
    return 0;
}

// 投げる前に手放している。
// Released before the throw.
int freed_before_throw(std::size_t n, int flag)
{
    int* p = (int*)std::malloc(n * sizeof(int));
    if (p == nullptr) {
        return -1;
    }
    if (flag < 0) {
        std::free(p);
        throw std::runtime_error("bad");
    }
    std::free(p);
    return 0;
}

// try の中で確保して、try の外で解放している。例外が飛べば `free` に届かない。
// catch へ入るのは、投げうる呼び出しの直前まで進んだ状態からなので、そこで
// 握っていた資源もそのまま見える。
// Acquired inside the try and released after it, so a throw never reaches the
// `free`. A catch is entered from the state as it stood just before the call
// that may throw, so what was held there is seen as it was.
int acquire_in_try(std::optional<int> o, std::size_t n)
{
    int* p = nullptr;
    try {
        p = (int*)std::malloc(n * sizeof(int));
        if (p == nullptr) {
            return -1;
        }
        int v = o.value();
        (void)v;
    } catch (...) {
        return -2;
    }
    std::free(p);
    return 0;
}

// catch の中でも手放している。
// Released inside the catch as well.
int released_in_catch(std::optional<int> o, std::size_t n)
{
    int* p = nullptr;
    try {
        p = (int*)std::malloc(n * sizeof(int));
        if (p == nullptr) {
            return -1;
        }
        int v = o.value();
        (void)v;
    } catch (...) {
        std::free(p);
        return -2;
    }
    std::free(p);
    return 0;
}

// 呼び出し先が投げた例外を、ここで捕まえる。呼び出しのところが例外の飛びうる
// 地点なので、catch へはその直前の状態から入る。投げないと宣言したこの関数から
// 例外は出ていかない。
// An exception thrown by a callee is caught here. A call is where an exception
// can leave, so the catch is entered from the state just before it. No
// exception leaves this function, which is declared not to throw.
int caught_from_callee(std::optional<int> o) noexcept
{
    int r = -1;
    try {
        r = o.value();
        if (r < 0) {
            r = 0;
        }
    } catch (...) {
        r = 0;
    }
    return r;
}

// 呼び出し先は、投げるまでに書き換えているかもしれない。catch へ入る状態では、
// その呼び出しの効果が入る前に戻すが、「何も起きていない」とは言えない。
// `modifies` に挙がっている先は未知に戻す。
// A callee may have written before it threw. The state a catch is entered with
// goes back to before that call's effects, but that is not the same as nothing
// having happened: what its `modifies` names is returned to an unknown value.
void fill_or_throw(int* p, int x);
int value_after_throw(int* p)
{
    *p = 1;
    try {
        fill_or_throw(p, 2);
    } catch (...) {
        return *p;         // 1 のままとは限らない
    }
    return 0;
}

// 投げうる関数にも事後条件を書ける。事後条件は正常に戻ったときの約束なので、
// `throw` で抜けた経路には課さない（投げうることは `throws` のほうで言う）。
// A function that may throw can carry a postcondition too: a postcondition is a
// promise about returning normally, so it is not imposed on a path that left by
// `throw` -- that it may throw is said by `throws`.
int positive_or_throw(int x)
{
    if (x < 0) {
        throw std::runtime_error("negative");
    }
    return x;
}

// catch 節で受けた例外オブジェクトは、中身を追わない。参照で受ける形
// （`catch (const std::exception&)`）も扱えるので、捕まえたあとの処理そのものは
// 検証できる。
// The exception object a catch clause receives is not followed. Catching by
// reference is handled, so what happens after catching can still be verified.
int fallback_on_throw(int x) noexcept
{
    try {
        return positive_or_throw(x);
    } catch (const std::exception&) {
        return 0;
    }
}
