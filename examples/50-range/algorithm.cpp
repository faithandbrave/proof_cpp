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

// `std::clamp` は `hi < lo` のとき動作が未定義である（[alg.clamp]/2）。上限と
// 下限を取り違えた呼び出しが、そのまま通ってしまう。事前条件として置いてある
// ので、定数で取り違えた形も、確かめていない形も捕まる。
// `std::clamp` is undefined when `hi < lo` ([alg.clamp]/2): the bounds swapped
// by mistake would otherwise go through. It is a precondition, so both a
// constant mix-up and an unchecked pair are caught.
int clamp_to_percent(int x)
{
    return std::clamp(x, 0, 100);
}

int clamp_with_swapped_bounds(int x)
{
    return std::clamp(x, 100, 0);
}

int clamp_unchecked(int x, int low, int high)
{
    return std::clamp(x, low, high);
}

int clamp_guarded(int x, int low, int high)
{
    if (high < low) {
        return x;
    }
    return std::clamp(x, low, high);
}

// 対を取るアルゴリズムは、両方が同じ列から来ていなければならない
// （[algorithms.requirements]/1）。別々の列から取った対は範囲にならない。
// An algorithm taking a pair needs both from one sequence
// ([algorithms.requirements]/1); a pair from two sequences is no range.
#include <numeric>

int count_positive(std::vector<int>& v)
{
    return static_cast<int>(
        std::count_if(v.begin(), v.end(), [](int x) { return x > 0; }));
}

int count_across_two(std::vector<int>& a, std::vector<int>& b)
{
    return static_cast<int>(
        std::count_if(a.begin(), b.end(), [](int x) { return x > 0; }));
}

void fill_in_order(std::vector<int>& v)
{
    std::iota(v.begin(), v.end(), 0);
}

// `nth_element` は `[first, nth)` と `[nth, last)` の両方が範囲であること。
// Both halves must be ranges.
void select_median(std::vector<int>& v)
{
    std::nth_element(v.begin(), v.begin(), v.end());
}

// 探すだけ・見るだけのアルゴリズムも、対が同じ列から来ていなければならない。
// Algorithms that only search or inspect need the pair from one sequence too.
bool holds_value(std::vector<int>& v, int wanted)
{
    return std::binary_search(v.begin(), v.end(), wanted);
}

bool holds_across_two(std::vector<int>& a, std::vector<int>& b, int wanted)
{
    return std::binary_search(a.begin(), b.end(), wanted);
}

// 対を 2 つ取るアルゴリズムは、どちらの対も同じ列から来ていなければならない。
// 1 つめだけ見ていたころは、2 つめを混ぜた呼び出しが素通りしていた。
// An algorithm taking two pairs needs each pair from one sequence. While only
// the first was checked, mixing the second went through.
bool contains_all(std::vector<int>& whole, std::vector<int>& part)
{
    return std::includes(whole.begin(), whole.end(), part.begin(), part.end());
}

bool contains_all_second_mixed(std::vector<int>& whole, std::vector<int>& part,
                               std::vector<int>& other)
{
    return std::includes(whole.begin(), whole.end(), part.begin(), other.end());
}

// 正しい使い方を咎めていないこと。対で範囲を表さないものを「同じ列から」の
// 検査に入れると、ここが反例になる。実際、`iter_swap` を入れてしまい、別々の
// 列の要素を交換する正しい形が反例になった。
// Correct uses must not be faulted. Putting something whose pair is no range
// into the same-sequence check turns these into counterexamples, as happened
// with `iter_swap`, whose whole point is swapping across two sequences.
void swap_across_two(std::vector<int>& a, std::vector<int>& b)
{
    std::iter_swap(a.begin(), b.begin());
}

void merge_into(std::vector<int>& a, std::vector<int>& b, std::vector<int>& out)
{
    std::merge(a.begin(), a.end(), b.begin(), b.end(), out.begin());
}

// 探す側にも、対を 2 つ取るものがある（`search` / `find_first_of` /
// `find_end`）。1 つしか見ていなかったころは、2 つめを混ぜた呼び出しが
// 素通りしていた。二つの列を渡す正しい形は通る。
// Some searching algorithms take two pairs as well. While only the first was
// checked, mixing the second went through; the correct form with two sequences
// goes through.
bool has_subsequence(std::vector<int>& hay, std::vector<int>& needle)
{
    return std::search(hay.begin(), hay.end(), needle.begin(), needle.end())
        != hay.end();
}

bool has_subsequence_mixed(std::vector<int>& hay, std::vector<int>& needle,
                           std::vector<int>& other)
{
    return std::search(hay.begin(), hay.end(), needle.begin(), other.end())
        != hay.end();
}
