// optional が値を持っているかどうか。
//
// 空のものを参照外しするのは未定義動作である（[optional.observe]）。`nullopt`
// で作ったもの、既定で構築したもの、`reset` したものは空で、`emplace` や
// `make_optional` で入れたものは持っている。
//
// `operator->` も同じ事前条件を持つ。`value()` は投げるので未定義動作ではない。
//
// Whether an optional is holding a value.
//
// Dereferencing an empty one is undefined ([optional.observe]). One made with
// `nullopt`, default-constructed or `reset` is empty; one filled by `emplace` or
// `make_optional` holds. `operator->` carries the same precondition, while
// `value()` throws and so is not undefined.
//
//   .venv/bin/python -m cirproof examples/75-optional/holding.cpp --std c++17
#include <optional>

struct Point {
    int x;
    int y;
};

// `nullopt` で作ったものは空である。反例が出る。
// Made with `nullopt` it is empty, and this is refuted.
int deref_nullopt()
{
    std::optional<int> o = std::nullopt;
    return *o;
}

// `make_optional` で作ったものは持っている。通る。
// Made with `make_optional` it holds, and this goes through.
int deref_made()
{
    std::optional<int> o = std::make_optional<int>(7);
    return *o;
}

// `emplace` で入れたものも持っている。通る。
// Filled by `emplace` it holds too.
int deref_emplaced()
{
    std::optional<int> o;
    o.emplace(7);
    return *o;
}

// `reset` したあとは空である。反例が出る。
// After `reset` it is empty, and this is refuted.
int deref_after_reset()
{
    std::optional<int> o = std::make_optional<int>(7);
    o.reset();
    return *o;
}

// `operator->` も同じ事前条件を持つ。確かめれば通る。
// `operator->` carries the same precondition; checked, it goes through.
int arrow_checked(const std::optional<Point>& o)
{
    if (!o.has_value()) {
        return 0;
    }
    return o->x;
}

// 確かめずに `operator->` を使う。反例が出る。
// `operator->` used unchecked: a counterexample.
int arrow_unchecked(const std::optional<Point>& o)
{
    return o->x;
}
