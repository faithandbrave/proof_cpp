// 個数で区切るアルゴリズム。
//
// `std::fill_n` や `std::copy_n` は、終端ではなく個数で触る範囲が決まる。個数が
// 領域に収まっていなければ範囲外である。
//
// 収まることを事前条件として書くと、大きさの分からないポインタを渡す呼び出しが
// 必ず落ちる。契約表だけに置ける節 `counted_range` を足し、大きさの分かる領域で
// だけ確かめ、分からない領域では確かめていないことを報告するようにした。契約に
// `size p` を書けば確かめられる。
//
// Algorithms bounded by a count.
//
// `std::fill_n` and `std::copy_n` take their range from a count rather than a
// terminator. A count that does not fit in the region goes out of range.
//
// Writing that it fits as a precondition makes every call that passes a pointer
// of unknown size fail. A clause only the table can carry, `counted_range`, now
// checks it where the size is known and reports it as unchecked where it is not.
// Writing `size p` in the contract makes it checkable.
//
//   .venv/bin/python -m cirproof examples/76-reach/counted.cpp --std c++17
#include <algorithm>
#include <vector>

// 収まっている。通る。
// It fits, and it goes through.
void fill_fits()
{
    int a[4];
    std::fill_n(a, 4, 0);
}

// 越えている。反例が出る。
// It overruns: a counterexample.
void fill_overruns()
{
    int a[4];
    std::fill_n(a, 100, 0);
}

void copy_fits()
{
    int a[4];
    int b[4] = {1, 2, 3, 4};
    std::copy_n(b, 4, a);
}

void copy_overruns()
{
    int a[4];
    int b[4] = {1, 2, 3, 4};
    std::copy_n(b, 100, a);
}

// 大きさを契約に書けば、ポインタで受け取っても確かめられる。
// With the size in the contract, a pointer argument can be checked too.
void fill_sized(int* p, int n)
{
    std::fill_n(p, n, 0);
}

// 書かなければ、確かめていないことが報告される。
// Without it, the check is reported as not done.
void fill_unsized(int* p, int n)
{
    std::fill_n(p, n, 0);
}

// 作って入れる側も、個数で範囲が決まる。
// Generating into a range is bounded by a count too.
#include <memory>

void generate_overruns()
{
    int a[4];
    std::generate_n(a, 100, [] { return 0; });
}

void generate_fits()
{
    int a[4];
    std::generate_n(a, 4, [] { return 0; });
}

// まだ構築していない記憶域へ作る側も同じ。
// Constructing into raw storage is the same.
void uninitialized_overruns()
{
    alignas(int) char buf[16];
    int* p = reinterpret_cast<int*>(buf);
    std::uninitialized_fill_n(p, 100, 0);
}

// コンテナのイテレータを渡す形。イテレータ自体は小さなオブジェクトなので、
// そのまま測るとイテレータの大きさと個数を比べることになり、正しい呼び出しが
// 必ず範囲外と報告される。指している列までたどってから測る。
// Passing a container's iterator. The iterator is itself a small object:
// measured as is, its own size is compared with the count and a correct call is
// always reported out of bounds. The sequence it points into is followed first.
void copy_three_checked(std::vector<int>& from, std::vector<int>& into)
{
    std::copy_n(from.begin(), 3, into.begin());
}

void copy_three_unchecked(std::vector<int>& from, std::vector<int>& into)
{
    std::copy_n(from.begin(), 3, into.begin());
}
