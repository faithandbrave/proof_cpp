// 要素を足していくループ。
// A loop that adds up the elements.
//
// 要素数だけでは `s += v[i]` の桁あふれを排除できない。要素の値を量化子で縛り、
// 合計と添字を結ぶ不変条件を置くと、停止性まで込みで証明できる。
//
// 不変条件は 4 つ要る。要素数の上限、全要素の範囲、添字の範囲、そして合計の
// 大きさを添字で抑えるもの。合計を定数で抑えようとすると、最後の 1 回で境界を
// 越える経路が残って保存が崩れる。添字との関係で書くと通る。
//
// The count alone cannot rule out the overflow of `s += v[i]`. Bounding the
// values with a quantifier and relating the running total to the index proves
// it, termination included.
//
// Four invariants are needed: the bound on the count, the range of every
// element, the range of the index, and the size of the total held down by the
// index. Holding the total down by a constant leaves a path where the last
// step crosses the bound and preservation fails; relating it to the index
// goes through.
//
//   .venv/bin/python -m cirproof examples/66-sum/bounded.cpp --std c++23
#include <cstddef>
#include <vector>

int total(const std::vector<int>& v)
{
    int s = 0;
    for (std::size_t i = 0; i < v.size(); ++i) {
        s += v[i];
    }
    return s;
}
