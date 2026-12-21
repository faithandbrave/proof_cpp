// std::optional が値を持つことになる操作。
// The operations that leave a std::optional holding a value.
//
// 値から構築したり値を代入したりすれば、値を持つことが確定する。nullopt を渡せば
// 持たない状態になる。どちらも規格が定めているので、判定なしで参照外ししてよい
// 場合と、そうでない場合が分かれる。
// Constructing from a value or assigning one settles that a value is held;
// passing nullopt leaves it empty. Both are prescribed, so whether a
// dereference needs a check is determined.
#include <optional>

// 値から構築しているので、値を持つ。
// Constructed from a value, so it holds one.
int from_value()
{
    std::optional<int> o = 5;
    return *o;
}

// 値を代入したので、値を持つ。
// A value was assigned, so it holds one.
int assigned()
{
    std::optional<int> o;
    o = 7;
    return *o;
}

// reset したので、値を持たない。
// After reset it holds nothing.
int after_reset()
{
    std::optional<int> o = 5;
    o.reset();
    return *o;
}
