// 値に依存する型（精製型と依存対）を使う。
// Using value-dependent types: refinement types and a dependent pair.
//
// `proof::ranged<int, 0, 100>` は「0 以上 100 以下の int」、`proof::fin<4>` は
// 「4 未満の添字」である。範囲は型の不変条件として持つので、構築のときに一度
// 確かめれば、そのあとは範囲内であることを契約に書かずに使える。
// 証明器はこのライブラリを知っているので、この翻訳単位の `.proof` には、
// ライブラリの型についての契約が 1 行も書かれていない。
//
// `proof::ranged<int, 0, 100>` is an int between 0 and 100 and `proof::fin<4>`
// an index below 4. The range is the invariant of the type, so checking it once
// at construction is enough and later uses need no contract of their own. The
// verifier knows this library, so the `.proof` beside this file says nothing
// about any of its types.
#include "proof/dependent.hpp"

// 範囲を型に持たせる。構築のところだけが、範囲を確かめる場所になる。
// The range goes into the type; construction is the only place that checks it.
int clamp_to_percent(int v)
{
    if (v < 0) {
        v = 0;
    }
    if (v > 100) {
        v = 100;
    }
    proof::ranged<int, 0, 100> percent(v);
    return percent.get();
}

// 型が範囲を持っているので、足し算の桁あふれは起きえない。100 + 100 は int に
// 収まるからである。収まらない足し算は、事前条件として呼び出し側で止まる。
// The type carries the range, so the addition cannot overflow: 100 + 100 fits
// in an int. One that would not fit is stopped at the call site.
int sum_of_two(int a, int b)
{
    proof::ranged<int, 0, 100> x(a);
    proof::ranged<int, 0, 100> y(b);
    return x.get() + y.get();
}

// 範囲を確かめずに型へ入れると、構築の事前条件で止まる。
// Putting a value into the type without checking its range is stopped by the
// precondition of construction.
int unchecked_percent(int v)
{
    proof::ranged<int, 0, 100> percent(v);
    return percent.get();
}

// 添字の型が範囲を持っているので、`at` には事前条件が要らない。境界検査が
// 消えるのは、型が値への依存を持っているからである。
// The index type carries the range, so `at` needs no precondition: the bound
// check disappears because the type depends on the value.
int third_element()
{
    proof::vec<int, 4> a{{10, 20, 30, 40}};
    proof::fin<4> k(2);
    return a.at(k);
}

// 添字を作るところが、範囲を確かめる唯一の場所になる。
// Building the index is the one place where the range is checked.
int element_at(proof::vec<int, 4> a, unsigned long i)
{
    proof::fin<4> k(i);
    return a.at(k);
}

// 長さを型に持てない場合。長さと領域の組（依存対）にして、長さは実行時に持つ。
// 添字が長さ未満であることは、型ではなく事前条件として払う。
// When the length cannot sit in the type: a pair of a length and a region, with
// the length known at run time. The index being below it is paid for as a
// precondition rather than by the type.
int first_of(int* p, unsigned long n)
{
    proof::sized<int> s(p, n);
    if (s.size() == 0) {
        return 0;
    }
    return s.at(0);
}
