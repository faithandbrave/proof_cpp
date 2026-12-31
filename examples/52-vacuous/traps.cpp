// 契約が空振りしないこと。
// Contracts that do not quietly say nothing.
//
// 検証器のいちばん危険な誤りは、反例を見逃すことではなく、書いた契約が何も
// 言っていない状態で「証明できた」と報告することである。この例は、そうなり
// やすい書き方を集めて、どれも反例が出ることを確かめる。
// The most dangerous fault in a verifier is not missing a counterexample but
// reporting a proof when the contract written down says nothing at all. This
// example collects the forms most likely to end up that way and checks that
// each is refuted.
//
// 実際に一度そうなっていた。`0 ≤ result ≤ 10` を `(0 ≤ result) ≤ 10` と読んで
// いたため、真偽値と数の比較になって常に成り立ち、1000000 を返す関数で証明が
// 通っていた。
// It did happen once: `0 ≤ result ≤ 10` was read as `(0 ≤ result) ≤ 10`, a
// truth value compared with a number, which always holds; a function returning
// 1000000 was proved against it.
#include <cstddef>

// 連鎖した比較。範囲の外の値を返している。
// A chained comparison. The value returned is outside the range.
int out_of_range(int x) noexcept
{
    return 1000000;
}

// 否定と論理積。どちらの項も成り立たない。
// Negation and conjunction. Neither conjunct holds.
int both_wrong(int x) noexcept
{
    return 0;
}

// 含意。前件が成り立つのに後件が成り立たない。
// An implication whose antecedent holds and whose consequent does not.
int implies_wrong(int x) noexcept
{
    return -1;
}

// 量化。ひとつも成り立っていない。
// A quantified claim that holds nowhere.
void leave_alone(int* a, int n) noexcept
{
}

// 乗算を `*` で書いた形。わざと違う値を返す。
// Multiplication written with `*`. A different value is returned on purpose.
int product(int w, int h) noexcept
{
    return w + h;
}
