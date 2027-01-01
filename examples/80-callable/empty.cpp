// 空の `std::function` を呼ぶ。
//
// 空のものを呼ぶと `std::bad_function_call` を投げる（[func.wrap.func.inv]）。
// 未定義動作ではないので、呼ぶこと自体は咎めない。投げないと宣言した関数から
// 呼んだときだけ、例外が外へ出ていくこととして報告する。
//
// 投げることと未定義動作を取り違えると、正しいコードを誤りとして報告してしまう。
// `at(n)` や `map::at` や `bitset::test` と同じ扱いである。
//
// Calling an empty `std::function`.
//
// Calling an empty one throws `std::bad_function_call`
// ([func.wrap.func.inv]). It is not undefined, so the call itself is not
// objected to; only a call from a function declared not to throw is reported, as
// an exception leaving it.
//
// Confusing throwing with undefined behaviour would report correct code as
// wrong. It is treated like `at(n)`, `map::at` and `bitset::test`.
//
//   .venv/bin/python -m cirproof examples/80-callable/empty.cpp --std c++17
#include <functional>

// 中身を入れずに呼ぶ。投げないと宣言したので反例が出る。
// Called without anything in it: having declared that it does not throw, this
// is refuted.
int call_empty()
{
    std::function<int()> f;
    return f();
}

// 入れてから呼ぶ。通る。
// Called after putting something in, and it goes through.
int call_set()
{
    std::function<int()> f = [] { return 7; };
    return f();
}

// 持っているかを確かめてから呼ぶ。通る。
// Checked for contents before calling, and it goes through.
int call_checked(std::function<int()>& f)
{
    if (!f) {
        return 0;
    }
    return f();
}

// 確かめずに呼ぶ。反例が出る。
// Called unchecked: a counterexample.
int call_unchecked(std::function<int()>& f)
{
    return f();
}

// 投げることを認めれば、空でも通る。
// Allowing it to throw, an empty one goes through.
int call_may_throw(std::function<int()>& f)
{
    return f();
}
