// `std::valarray` の添字と、`std::initializer_list` の先頭。
//
// `std::valarray` の範囲外の添字は未定義動作である（[valarray.access]）。大きさは
// 構築のときの引数で決まるので、契約からは `size this` として見える。
//
// `std::initializer_list` は空でありうる。空のときの `*begin()` は未定義動作だが、
// 生のポインタを返すので、この検証器では捕まえられない（78-found と同じ理由）。
// 旗は付けてあるので、イテレータとして扱う経路では効く。
//
// Subscripting a `std::valarray`, and the front of a `std::initializer_list`.
//
// An index out of range on a `std::valarray` is undefined ([valarray.access]).
// The size comes from the constructor's argument and shows up in a contract as
// `size this`.
//
// A `std::initializer_list` may be empty, and `*begin()` on an empty one is
// undefined. It returns a raw pointer, so this verifier cannot catch it (the
// same reason as in 78-found). The flag is set, so it does apply where the
// result is treated as an iterator.
//
//   .venv/bin/python -m cirproof examples/79-valarray/index.cpp --std c++17
#include <initializer_list>
#include <valarray>

// 範囲に収まっている。通る。
// Inside the range, and it goes through.
double last_element()
{
    std::valarray<double> v(4);
    return v[3];
}

// 越えている。反例が出る。
// Out of range: a counterexample.
double past_the_end()
{
    std::valarray<double> v(4);
    return v[100];
}

// 構築のときの大きさが、そのまま要素数になる。
// The size given at construction is the element count.
std::size_t size_of()
{
    std::valarray<double> v(7);
    return v.size();
}

// 添字を契約で縛れば、引数で受け取っても通る。
// With the index bounded by the contract, an argument goes through too.
double at_index(int i)
{
    std::valarray<double> v(4);
    return v[i];
}

double at_unbounded(int i)
{
    std::valarray<double> v(4);
    return v[i];
}

// 初期化子リストの要素数。
// The element count of an initializer list.
std::size_t count_of(std::initializer_list<int> xs)
{
    return xs.size();
}

// 範囲 for は `begin` と `end` を呼ぶ。契約は当たるが、この形はまだ通らない。
// `begin` が返す生のポインタに、どこを指しているかを与えていないので、範囲 for
// が置く `__begin1` が「未初期化のポインタ」として咎められる。指す先を与えると
// 「null ではない」と言ったことになるため、安易には足せない（59-unknown を参照）。
//
// A range-based for calls `begin` and `end`. The contract applies, but this
// shape does not go through yet: the raw pointer `begin` returns is not given
// anything to point at, so the `__begin1` the loop sets up is reported as an
// uninitialized pointer. Giving it a target would amount to saying it is not
// null, so it cannot simply be added (see 59-unknown).
int sum_of(std::initializer_list<int> xs)
{
    int total = 0;
    for (int x : xs) {
        total += x;
    }
    return total;
}
