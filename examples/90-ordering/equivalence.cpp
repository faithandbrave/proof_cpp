// 同値関係のコンセプト。3 つの法則（反射・対称・推移）が、それぞれ別の例で要る。
// The equivalence-relation concept: reflexivity, symmetry and transitivity,
// each needed by a different example.
#include <concepts>
#include <functional>

// 反射性が要る / needs reflexivity
template <std::equivalence_relation<int, int> R>
bool same_as_self(int a, R eq)
{
    return eq(a, a);
}

// 対称性が要る / needs symmetry
template <std::equivalence_relation<int, int> R>
bool forward_implies_back(int a, int b, R eq)
{
    if (!eq(a, b)) { return true; }
    return eq(b, a);
}

// 推移性が要る / needs transitivity
template <std::equivalence_relation<int, int> R>
bool chains(int a, int b, int c, R eq)
{
    if (!eq(a, b)) { return true; }
    if (!eq(b, c)) { return true; }
    return eq(a, c);
}

bool u1(int x) { return same_as_self(x, std::equal_to<int>{}); }
bool u2(int x, int y) { return forward_implies_back(x, y, std::equal_to<int>{}); }
bool u3(int x, int y, int z) { return chains(x, y, z, std::equal_to<int>{}); }
