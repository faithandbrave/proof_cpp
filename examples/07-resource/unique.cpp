// std::unique_ptr が持っている値。
// The value a std::unique_ptr holds.
//
// `make_unique` に渡した値を覚えておく。ムーブ代入では相手の持っていたものを
// 受け取るので、古い値が残ることはない。契約の無い関数を通したあとは忘れる。
// The value handed to `make_unique` is remembered. A move assignment takes over
// what the other held, so a stale value never survives, and it is forgotten
// after a call with no contract.
//
//   .venv/bin/python -m cirproof examples/07-resource/unique.cpp --std c++23
#include <memory>

int made() noexcept
{
    auto p = std::make_unique<int>(3);
    return *p;
}

int made_negative() noexcept
{
    auto p = std::make_unique<int>(-5);
    return *p;
}

// ムーブ代入のあとは、新しく持ったものになる。
// After a move assignment, what is held is the new one.
int moved() noexcept
{
    auto p = std::make_unique<int>(3);
    p = std::make_unique<int>(7);
    return *p;
}
