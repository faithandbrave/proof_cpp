// コンセプトの要件を満たさない比較子。C++ は通すが（コンセプトが縛るのは構文
// だけなので）、公理を仮定すると偽の証明になる。本体が見えるなら、満たして
// いないことを見て取れる。
// A comparator that does not meet the concept's requirement. C++ accepts it --
// a concept constrains syntax alone -- and assuming the axioms would produce a
// false proof. When the body is in view, the violation is visible.
#include <concepts>

// 呼ぶたびに答えが変わる。非対称性も推移性も成り立たない。
// The answer changes from call to call: neither asymmetry nor transitivity.
struct Evil {
    mutable int calls = 0;
    bool operator()(int a, int b) const
    {
        ++calls;
        return calls == 1 ? a < b : b < a;
    }
};

// 証明できない: `Evil` は要件を満たしていないので、公理を仮定に使わない。
// 実行すると両方向が成り立ち、戻り値は true になる。
// Not proved: `Evil` does not meet the requirement, so the axioms are not
// assumed. Run it and both directions hold, so the result is true.
template <std::strict_weak_order<int, int> C>
bool both_ways(int a, int b, C comp)
{
    return comp(a, b) && comp(b, a);
}

bool use_it(int x, int y) { return both_ways(x, y, Evil{}); }
