// 仕様のなかだけで使う関数と、帰納法で証明する補題。
// A function that exists only in the specification, and a lemma proved by
// induction.
//
// 「0 から n までの総和」は、C++ の側に対応する実装がなくても仕様には出てくる。
// `ghost fn` で漸化式を公理として与え、閉じた式と一致することを帰納法で証明し、
// ループの不変条件からその両方を使う。
// "The sum from 0 to n" appears in a specification whether or not the C++ side
// has anything to match it. A `ghost fn` gives the recurrence as axioms, a
// lemma proves by induction that it equals the closed form, and a loop
// invariant uses both.
#include <cstddef>

// 足していく版。不変条件が漸化式そのものになる。
// The accumulating version, whose invariant is the recurrence itself.
int sum_loop(int n)
{
    int acc = 0;
    for (int i = 0; i < n; ++i) {
        acc += i + 1;
    }
    return acc;
}

// 閉じた式で求める版。補題が証明できていれば、同じ値だと言える。
// The closed form. Given the lemma, it is the same value.
int sum_closed(int n)
{
    return n * (n + 1) / 2;
}

// 1 つずれている版。事後条件の反例が出る。
// The off-by-one version: the postcondition is refuted.
int sum_loop_broken(int n)
{
    int acc = 0;
    for (int i = 0; i < n; ++i) {
        acc += i;
    }
    return acc;
}
