// アルゴリズムに渡す範囲。
// The range handed to an algorithm.
//
// `[first, last)` は範囲でなければならない。first から last へ到達できること、
// つまり同じ列から取った、その並びのイテレータであることが要る
// （[algorithms.requirements]/1）。そうでなければ動作は未定義である。
// A `[first, last)` must be a range: last has to be reachable from first, which
// means both come from the same sequence and in that order
// ([algorithms.requirements]/1). Otherwise the behaviour is undefined.
//
// 証明器はイテレータに「どの列から取ったか」を覚えさせてある（参照の無効化を
// 見るために持っている情報で、ここにも効く）。別々の列から取った対と、末尾の
// ひとつ先を先頭として渡した形が、それだけで分かる。
// The verifier has each iterator remember which sequence it came from -- the
// same information it keeps to catch invalidated references -- and that is
// enough to tell a pair taken from different sequences, and one handed the end
// as its start.
#include <algorithm>
#include <vector>

// 同じ列から、正しい並びで渡している。
// From the same sequence, in the right order.
void sorted(std::vector<int>& v)
{
    std::sort(v.begin(), v.end());
}

// 別々の列から取ったイテレータ。
// Iterators taken from different sequences.
void mixed(std::vector<int>& v, std::vector<int>& w)
{
    std::sort(v.begin(), w.end());
}

// 先頭と末尾が逆。
// The start and the end the wrong way round.
void reversed(std::vector<int>& v)
{
    std::sort(v.end(), v.begin());
}

// 探す側のアルゴリズムは、見つからなければ末尾のイテレータを返す。参照外しの前
// に末尾と比べる必要がある。守らない形は反例が出る。
// A search algorithm returns the end iterator when it finds nothing, so the
// result has to be compared with the end before it is dereferenced. Leaving that
// out is refuted.
#include <algorithm>

int guarded_find(const std::vector<int>& v, int k) noexcept
{
    auto it = std::find(v.begin(), v.end(), k);
    if (it != v.end()) {
        return *it;
    }
    return 0;
}

int unguarded_find(const std::vector<int>& v, int k) noexcept
{
    auto it = std::find(v.begin(), v.end(), k);
    return *it;
}
