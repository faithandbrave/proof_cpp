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
