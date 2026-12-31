// イテレータを動かした先が終端かどうか。
// Whether an iterator, once moved, is past the end.
//
// 最後の要素から進めれば終端になる。「動かしたら終端ではない」と断じていると、
// 要素がひとつの列で `++it` してから参照外ししても通ってしまう。実際にそう
// なっていた。
//
// 動かした先は分からない、とするのが正しい。そのうえで `it != v.end()` という
// 見張りが「終端ではない」を立てる。終端と違うものは終端ではないからである。
// 断じるのをやめても、見張りのある書き方はこれまでどおり通る。
//
// Moving on from the last element reaches the end. Asserting that an iterator
// moved is not past the end lets `++it` on a one-element sequence be
// dereferenced, which is what happened here.
//
// The right reading is that where it lands is unknown, and the guard
// `it != v.end()` is what establishes that it is not past the end: what differs
// from the end is not the end. Dropping the assertion leaves the guarded shape
// going through as before.
//
//   .venv/bin/python -m cirproof examples/67-iterator/past_end.cpp --std c++23
#include <vector>

// 見張りがある。通る。
// Guarded, and it goes through.
int last_of(const std::vector<int>& v)
{
    int last = 0;
    for (auto it = v.begin(); it != v.end(); ++it) {
        last = *it;
    }
    return last;
}

// 見張りがない。要素がひとつなら、進めた先は終端である。
// Unguarded: with one element, moving on lands at the end.
int past_the_end(const std::vector<int>& v)
{
    auto it = v.begin();
    ++it;
    return *it;
}
