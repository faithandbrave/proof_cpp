// 構造化束縛で組をほどく。
// Taking a pair apart with a structured binding.
//
// `auto [a, b] = p;` は `std::get<0>(p)` と `std::get<1>(p)` を通る。この
// `get` と組のメンバを結んでおかないと、ほどいた値が元のメンバと切れてしまい、
// 呼び出し側が範囲を書いても効かない。組の要素は番号ではなく `first` /
// `second` という名前で持っているので、マングル名の番号をその名前へ直して結ぶ。
//
// `auto [a, b] = p;` goes through `std::get<0>(p)` and `std::get<1>(p)`.
// Unless that `get` is tied to the members of the pair, the values taken out are
// cut off from them and a range written by the caller has no effect. The
// elements are held under the names `first` and `second` rather than by number,
// so the number in the mangled name is turned into that name.
//
// 値で受け取ると、契約から `p.first` と書けない（値渡しの構造体のメンバは
// 事前条件に書けない）。参照で受け取れば書ける。
//
// Taken by value, `p.first` cannot be written in a contract -- a member of a
// by-value struct cannot appear in a precondition. Taken by reference it can.
//
//   .venv/bin/python -m cirproof examples/63-binding/pair.cpp --std c++23
#include <utility>

// 参照で受け取る。要素の範囲を書けば、和が桁あふれしないことを証明できる。
// Taken by reference: with the range of the elements written, the sum is proved
// not to overflow.
int sum_of(const std::pair<int, int>& p)
{
    auto [a, b] = p;
    return a + b;
}

// 値で受け取っても書ける。構造化束縛は組を一時オブジェクトへ写してから `get`
// を呼ぶので、組のコピー構築も結んである。構築なので、代入と違って古い状態と
// 矛盾する心配がなく、等式で結んでよい。
// Taken by value it can be written too. A structured binding copies the pair
// into a temporary before calling `get`, so that copy construction is tied as
// well; being construction rather than assignment, there is no old state to
// contradict and an equation is safe.
int sum_by_value(std::pair<int, int> p)
{
    auto [a, b] = p;
    return a + b;
}


// 範囲を書かなければ、桁あふれが反例になる。
// Without the range, the overflow is a counterexample.
int sum_unbounded(const std::pair<int, int>& p)
{
    auto [a, b] = p;
    return a + b;
}

// 2 つの値から作った組は、その値をそのまま持つ。マングル名の末尾が参照 2 つに
// なるので、コピー構築（参照 1 つ）と見分けて結んである。
// A pair built from two values holds them: the mangled name ends in two
// references, which tells it apart from copy construction with one.
int from_values(int a, int b)
{
    std::pair<int, int> p(a, b);
    return p.first + p.second;
}
