// 参照引数の契約。
// Contracts on reference parameters.
//
// C++ では参照の名前がそのまま対象を指す。契約のなかでも同じで、`int&` の引数は
// 名前だけで対象の値を表す。ポインタのつもりで `*a` と書いても同じものとして
// 読む。入れ替わったことを言うには、入口の値を `old` で指す。
// In C++ the name of a reference denotes the object itself. It is the same in a
// contract: a parameter of type `int&` denotes the value by name alone, and
// writing `*a` as though it were a pointer reads as the same thing. To say the
// two were exchanged, the values at entry are named with `old`.
//
// クラスへの参照（`const vector&` など）は場所のままである。`size v` のように
// 場所を取る関数へ渡すからである。
// A reference to a class -- `const vector&` and the like -- stays a place,
// because it is handed to functions that take one, as in `size v`.
#include <cstddef>
#include <vector>

void swap_two(int& a, int& b) noexcept
{
    int t = a;
    a = b;
    b = t;
}

// 控えずに書くと、両方が元の b になる。
// Written without saving first, both end up as the old b.
void swap_broken(int& a, int& b) noexcept
{
    a = b;
    b = a;
}

// クラスへの参照は場所のまま扱う。
// A reference to a class is handled as a place.
std::size_t size_of(const std::vector<int>& v) noexcept
{
    return v.size();
}

// 参照を返す関数の事後条件。`result` は場所なので、返した先の値は `*result` で
// 指す。数に直してしまうと、返した先について何も言えない。
// A postcondition on a function returning a reference. `result` is a place, so
// the value behind it is named `*result`. Forced into a number, there would be
// nothing to say about what was returned.
int& pick(int* a, int i) noexcept
{
    return a[i];
}
