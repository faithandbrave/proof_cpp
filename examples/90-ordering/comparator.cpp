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

// 証明できる: 非対称性から、両方向が同時に成り立つことはない。2 回目の呼び出しが
// 同じ値についての比較であることも要る。コンセプトは述語が引数を書き換えないことを
// 課すので、呼び出しをまたいで値を忘れない。
// Proved: asymmetry rules out both directions at once. The second call has to
// compare the same values, and it does: a concept requires a predicate not to
// modify its arguments, so nothing is forgotten across the call.
template <std::strict_weak_order<int, int> C>
bool never_both_ways(int a, int b, C comp)
{
    return comp(a, b) && comp(b, a);
}

bool use_irreflexive(int x) { return never_less_than_self(x, std::less<int>{}); }
bool use_asymmetric(int x, int y) { return never_both_ways(x, y, std::less<int>{}); }
