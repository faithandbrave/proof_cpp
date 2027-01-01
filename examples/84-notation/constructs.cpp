// 仕様の記法のうち、例のどれも使っていなかったもの。
//
// 記法を数えたところ、`≥`、`λ`、`predicate`、`nul`、`owned` が一度も書かれて
// いなかった。書けるのに試していない記法は、壊れても気づけない。契約の節を
// 数えたときと同じことである。
//
// Constructs of the specification language that no example used.
//
// Counting them showed that `≥`, `λ`, `predicate`, `nul` and `owned` had never
// been written. A construct that can be written and is never tried can break
// unnoticed, the same as with the contract clauses.
//
//   .venv/bin/python -m cirproof examples/84-notation/constructs.cpp --std c++17
#include <cstring>
#include <mutex>
#include <vector>

// `≥` を使う。
// Using `≥`.
bool at_least(int n, int limit)
{
    return n >= limit;
}

// `λ r. …` で戻り値を指す。`result` と同じものである。
// Naming the result with `λ r. …`, which is the same as `result`.
int doubled(int n)
{
    return n + n;
}

// `nul` は終端の位置で、C の文字列の長さそのものである。
// `nul` is the position of the terminator, which is the length of a C string.
std::size_t len_of(const char* s)
{
    return std::strlen(s);
}

// 述語を定義して、全称のなかで使う。要素の値は `elem` で指す。生のポインタでは
// 読み出しが `elem` と結びつかないので、列で受け取る（66-sum と同じ）。
// A predicate is defined and used inside a quantifier, naming element values
// with `elem`. Through a raw pointer a load does not tie to `elem`, so a
// sequence is taken instead (the same as in 66-sum).
int sum_small(const std::vector<int>& v)
{
    int total = 0;
    for (std::size_t i = 0; i < v.size(); i = i + 1) {
        total = total + v[i];
    }
    return total;
}

// `owned` は、ガードが握っている資源を指す。
// `owned` names the resource a guard is holding.
void takes(std::mutex& m)
{
    m.lock();
}

// 乗算のつもりで `×` を書いた場合。`×` は論理積で優先順位がいちばん低いので、
// `result ≡ 2 × 3` は `(result ≡ 2) × 3` と読まれる。黙って別の意味になるので、
// 数が連言の項に来たところで止めて、取り違えだと伝える。
// Writing `×` for multiplication. It is conjunction and binds loosest, so
// `result ≡ 2 × 3` reads as `(result ≡ 2) × 3`. The meaning changes silently,
// so a number as a conjunct stops the run and is reported as the mix-up it is.
int six_by_multiplication()
{
    return 2 * 3;
}
