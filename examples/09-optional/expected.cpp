// `std::expected` の観測。
// Observing a `std::expected`.
//
// `value()` は値を持たないときに `std::bad_expected_access` を投げるが、
// `error()` は値を持っているときに呼ぶと未定義動作である
// （[expected.object.obs]/12）。投げるのと未定義動作とで扱いが違う。
// `value()` throws `std::bad_expected_access` when no value is held, while
// `error()` is undefined behaviour when one is: a throw and undefined behaviour
// are not the same thing.
#include <expected>

// 値を持っているほうの枝で error() を呼んでいる。
// Calls `error()` on the branch that holds a value.
int wrong_error(const std::expected<int, int>& e)
{
    if (e.has_value()) {
        return e.error();
    }
    return 0;
}

// 確かめてから呼んでいる。
// Checked before calling.
int right_error(const std::expected<int, int>& e)
{
    if (!e.has_value()) {
        return e.error();
    }
    return 0;
}
