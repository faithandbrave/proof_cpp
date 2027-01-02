// コンセプトで制約した関数オブジェクト。規格がそのコンセプトに課す意味的な
// 要件を、処理系が公理として置く。
// A callable constrained by a concept: the semantic requirement the standard
// places on that concept is assumed by the verifier.
#include <concepts>
#include <functional>

// 証明できる: 狭義弱順序は非反射的なので、自分自身より小さくならない。
// Proved: a strict weak ordering is irreflexive, so nothing precedes itself.
template <std::strict_weak_order<int, int> C>
bool never_less_than_self(int a, C comp)
{
    return comp(a, a);
}

// 証明できない: 非対称性から偽になるはずだが、短絡評価で分かれた経路に公理が
// 届いていない。公理は経路によらず成り立つので、これは検証器の側の不足である。
// Not proved: asymmetry should rule this out, but the axioms do not reach the
// path that short-circuit evaluation splits off. A gap in the verifier: the
// axioms hold on every path.
template <std::strict_weak_order<int, int> C>
bool never_both_ways(int a, int b, C comp)
{
    return comp(a, b) && comp(b, a);
}

bool use_irreflexive(int x) { return never_less_than_self(x, std::less<int>{}); }
bool use_asymmetric(int x, int y) { return never_both_ways(x, y, std::less<int>{}); }
