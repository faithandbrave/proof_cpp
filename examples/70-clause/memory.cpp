// 確保と解放の節を、人が書いた契約で使う。
//
// `allocates` / `frees` / `owns` / `may_return_null` は、標準ライブラリの表では
// 使っているが、例のどれもが人の契約として書いていなかった。
//
// Allocation clauses written by hand.
//
// `allocates`, `frees`, `owns` and `may_return_null` are used in the standard
// library's table, but no example wrote one as a hand-written contract.
//
//   .venv/bin/python -m cirproof examples/70-clause/memory.cpp --std c++17
#include <cstdlib>

// 確保して返す。`allocates { result }` に挙げてあるので、持ったまま返ってよい。
// Allocates and returns it. Listed in `allocates { result }`, so returning while
// holding is allowed.
int* make()
{
    return static_cast<int*>(std::malloc(sizeof(int)));
}

// 挙げずに確保して返す。戻り値として渡したものは呼び出し元の持ち物になるので、
// 漏れではない。`allocates { result }` を書く値は、呼び出し側がその記憶域を
// 名前で指せるようになるところにある。
// Allocates and returns without listing it. What is handed over as the return
// value becomes the caller's, so it is not a leak. The value of writing
// `allocates { result }` is that the caller can then name that storage.
int* make_undeclared()
{
    return static_cast<int*>(std::malloc(sizeof(int)));
}

// 受け取って解放する。`frees { p }` に挙げてあるので、呼び出し側はここで渡した
// ものが解放されたと分かる。
// Takes it and releases it. Listed in `frees { p }`, so the caller knows what it
// passed has been released.
void dispose(int* p)
{
    std::free(p);
}

// 確保して解放する。釣り合うので何も宣言しなくてよい。malloc は失敗すると null を
// 返すので、使う前に確かめる。
// Allocates and releases: it balances, so nothing need be declared. `malloc`
// returns null on failure, so it is checked before use.
int round_trip()
{
    int* p = static_cast<int*>(std::malloc(sizeof(int)));
    if (p == nullptr) {
        return 0;
    }
    *p = 7;
    int value = *p;
    std::free(p);
    return value;
}

// 確保したものを使う前に確かめない。null かもしれない。
// What was allocated is used without being checked: it may be null.
int unchecked()
{
    int* p = static_cast<int*>(std::malloc(sizeof(int)));
    *p = 7;
    int value = *p;
    std::free(p);
    return value;
}

// 自分で確保して、自分の契約で解放を宣言した関数へ渡す。釣り合う。
// Allocated here and handed to a function that declares the release: it
// balances.
void through_dispose()
{
    int* p = make();
    if (p != nullptr) {
        dispose(p);
    }
}

// 渡さずに捨てる。解放し忘れとして報告される。
// Dropped without handing it over: reported as not released.
void drops_it()
{
    int* p = make();
    (void)p;
}
