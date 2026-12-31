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

// reset() のあとは空になる。`reset()` と `reset(q)` はマングル名が同じ（既定の
// 引数つきの関数ひとつ）なので、渡したポインタが null かどうかで見分けている。
// After `reset()` it is empty. `reset()` and `reset(q)` share one mangled name
// -- a single function with a default argument -- so they are told apart by
// whether the pointer handed in is null.
int after_reset() noexcept
{
    auto p = std::make_unique<int>(3);
    p.reset();
    return *p;                  // 空。参照外しは未定義動作
}

int after_reset_with(int* q) noexcept
{
    auto p = std::make_unique<int>(3);
    p.reset(q);
    return *p;
}

// release() は所有だけを手放す。資源は生きたままなので、受け取った側が解放する
// 責任を負う（[unique.ptr.single.modifiers]）。
// `release()` only hands over ownership. The storage is still there, so the
// responsibility to free it moves to whoever took the pointer.
void handed_over() noexcept
{
    std::unique_ptr<int> p(new int(3));
    int* raw = p.release();
    delete raw;
}

// 受け取っておいて解放していない。漏れる。
// Taken and not freed. It leaks.
void released_and_leaked() noexcept
{
    std::unique_ptr<int> p(new int(3));
    int* raw = p.release();
    (void)raw;
}

// release() のあとは空になっている。
// After `release()` it is empty.
int after_release() noexcept
{
    std::unique_ptr<int> p(new int(3));
    int* raw = p.release();
    delete raw;
    return *p;
}
