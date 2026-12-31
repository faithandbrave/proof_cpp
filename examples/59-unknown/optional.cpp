// optional について、知っていること以上を言っていないか。
// Not saying more about an optional than is known.
//
// 中身と「値を持つかどうか」を追えるようにした。追えるというのは知識を増やす
// ことなので、増やしすぎると偽の証明になる。どれも「証明できない」が正しい。
//
// What an optional holds, and whether it holds anything, are tracked. Tracking
// is adding knowledge, and adding too much is a false proof: every function
// here should fail to prove.
//
//   .venv/bin/python -m cirproof examples/59-unknown/optional.cpp --std c++23
#include <optional>

// (1) 2 回代入したのだから、最初の値ではない。
// (1) Assigned twice, so not the first value.
int twice_assigned()
{
    std::optional<int> o;
    o = 3;
    o = 7;
    return *o;
}

// (2) 入れ替えたのだから、元のままではない。
// (2) Swapped, so not what it was.
int swapped(int a, int b)
{
    std::optional<int> x(a);
    std::optional<int> y(b);
    x.swap(y);
    return *x;
}

// (3) 空にしたのだから、値は持たない。
// (3) Cleared, so it holds nothing.
bool reset_then_has()
{
    std::optional<int> o(5);
    o.reset();
    return o.has_value();
}

// (4) 受け取った optional の中身は分からない。
// (4) What an optional received holds is unknown.
int unknown_opt(std::optional<int> o)
{
    return o.value_or(0);
}
