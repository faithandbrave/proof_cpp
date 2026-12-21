// 本体の途中に置く表明と仮定。証明の足場になる。
// An assertion or an assumption inside a body: scaffolding for a proof.
//
// 事前条件と事後条件は関数の入口と出口にしか置けないので、途中でどこまで
// 分かっているかを確かめる手段がない。proof_assert を挟むと、反例が関数の
// 末尾ではなくその地点で出るので、どこで仮定が崩れたかが分かる。
// Pre- and postconditions sit only at the entry and the exit, leaving no way to
// check what is known in between. A proof_assert makes a counterexample appear
// at that point rather than at the end of the function.
//
//   .venv/bin/python -m cirproof examples/23-assert/scaffold.cpp --all \
//       -X=-Iinclude

#include "proof_cpp_contract.h"

// 途中の表明が成り立つことを示す。絞り込みが効いていることの確認になる。
// The assertion in the middle holds, confirming the narrowing took effect.
int clamp_and_halve(int x) {
    if (x < 0) {
        x = 0;
    }
    proof_assert(0 <= x);
    return x / 2;
}

// 表明が成り立たないパスがある。負の値がそのまま来る。
// There is a path where the assertion fails: a negative value arrives as is.
int halve_unchecked(int x) {
    proof_assert(0 <= x);
    return x / 2;
}

// 検証器に見えないところで保証されている事実を仮定する。証明はされないので、
// 報告には「仮定として使った」と残る。
// Assumes a fact guaranteed somewhere the verifier cannot see. It is not
// proved, so the report records it as assumed.
int from_trusted_source(int x) {
    proof_assume(0 <= x && x <= 100);
    proof_assert(x / 2 <= 50);
    return x / 2;
}
