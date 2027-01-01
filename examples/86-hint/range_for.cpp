// 範囲 for で歩くと、要素の値が使えない。
//
// 要素の値は `elem v j` で縛れるが、イテレータから取り出した値とは結びつかない。
// 位置を追っていないためである。添字で書けば（`v[i]`）結びつく。
//
// どちらも安全だが、範囲 for のほうは桁あふれを排除できない。出力だけを見ても
// 理由が分からないので、落ちたときに手がかりを出す。
//
// Walking with a range-based for leaves the element values unusable.
//
// Element values can be bounded with `elem v j`, but what an iterator yields is
// not tied to them: the position is not followed. Writing it with a subscript
// (`v[i]`) ties them.
//
// Both are safe, but the range-based form cannot rule out overflow. The output
// alone does not say why, so a hint is printed when it fails.
//
//   .venv/bin/python -m cirproof examples/86-hint/range_for.cpp --std c++17
#include <vector>

// 添字で歩く。要素の値が使えるので、桁あふれしないことまで言える。
// Walked by subscript: the element values are usable, so overflow can be ruled
// out.
int total_by_index(const std::vector<int>& v)
{
    int s = 0;
    for (std::size_t i = 0; i < v.size(); i = i + 1) {
        s += v[i];
    }
    return s;
}

// 範囲 for で歩く。要素の値が結びつかないので、桁あふれを排除できない。
// Walked with a range-based for: the element values are not tied, so overflow
// cannot be ruled out.
int total_by_range(const std::vector<int>& v)
{
    int s = 0;
    for (int x : v) {
        s += x;
    }
    return s;
}
