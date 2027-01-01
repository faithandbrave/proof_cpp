// 照合表にあって、例のどれも当てていなかった契約（確保）。
//
// `new (std::nothrow)` は失敗すると null を返す。投げないぶん、戻り値を確かめる
// 義務が呼び出し側に移る。`strdup` も同じで、こちらは複製した文字列を返す。
//
// Contracts in the table that no example reached (allocation).
//
// `new (std::nothrow)` returns null on failure. Not throwing, the duty to check
// the result moves to the caller. `strdup` is the same, returning a duplicate of
// the string.
//
//   .venv/bin/python -m cirproof examples/76-reach/allocation.cpp --std c++17
#include <cstdlib>
#include <cstring>
#include <memory>
#include <new>

// 確かめてから使い、最後に解放する。通る。
// Checked before use and released at the end, and it goes through.
int nothrow_checked()
{
    int* p = new (std::nothrow) int;
    if (p == nullptr) {
        return 0;
    }
    *p = 7;
    int value = *p;
    delete p;
    return value;
}

// 確かめずに使う。null かもしれないので反例が出る。
// Used unchecked: it may be null, so a counterexample.
int nothrow_unchecked()
{
    int* p = new (std::nothrow) int;
    *p = 7;
    int value = *p;
    delete p;
    return value;
}

// 配列版も同じ。形を合わせて解放する。
// The array form is the same, released with the matching form.
int nothrow_array()
{
    int* p = new (std::nothrow) int[4];
    if (p == nullptr) {
        return 0;
    }
    p[0] = 7;
    int value = p[0];
    delete[] p;
    return value;
}

// 解放せずに抜ける。反例が出る。
// Leaves without releasing: a counterexample.
int nothrow_leaks()
{
    int* p = new (std::nothrow) int;
    if (p == nullptr) {
        return 0;
    }
    *p = 7;
    return *p;
}

// `allocate_shared` が返すものは値を持っている。
// What `allocate_shared` returns holds a value.
int from_allocate_shared()
{
    std::allocator<int> a;
    std::shared_ptr<int> p = std::allocate_shared<int>(a, 7);
    return *p;
}

// `strdup` は複製を返す。null を返しうるので確かめてから使い、`free` で解放する。
// `strdup` returns a duplicate. It may return null, so it is checked before use
// and released with `free`.
std::size_t duplicate_length(const char* s)
{
    char* copy = strdup(s);
    if (copy == nullptr) {
        return 0;
    }
    std::size_t n = std::strlen(copy);
    std::free(copy);
    return n;
}

// 確かめずに使う。反例が出る。
// Used unchecked: a counterexample.
std::size_t duplicate_unchecked(const char* s)
{
    char* copy = strdup(s);
    std::size_t n = std::strlen(copy);
    std::free(copy);
    return n;
}
