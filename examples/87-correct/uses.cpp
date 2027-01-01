// 正しい使い方が咎められないこと。
//
// 照合表の項目ごとに、通る例と落ちる例の両方があるかを数えたところ、40 項目は
// 落ちる例しか無かった。落ちる例しか無い項目は、誤った反例を入れても気づけない。
// 実際、`iter_swap` を「対が同じ列から来ていること」の検査に入れてしまい、
// 別々の列の要素を交換する正しい形が反例になっていた。
//
// ここは、よく書く正しい形を並べて通ることを確かめる場所である。検出の例とは
// 逆向きで、反例が出たら負けになる。
//
// Correct uses must not be faulted.
//
// Counting the entries with a passing and a failing example each showed forty
// with only failing ones; there, a false counterexample is invisible. That is
// what happened with `iter_swap`, whose whole point is swapping across two
// sequences.
//
// Here the ordinary correct forms are collected: a counterexample is the
// failure, the reverse of the detection examples.
//
//   .venv/bin/python -m cirproof examples/87-correct/uses.cpp --std c++17
#include <cstring>
#include <memory>
#include <optional>
#include <stack>
#include <vector>

// 列を空にする。
// Emptying a sequence.
void clear_sequence(std::vector<int>& v)
{
    v.clear();
}

// 空の optional を尋ねる。
// Asking an empty optional.
bool optional_starts_empty()
{
    std::optional<int> value;
    return value.has_value();
}

// 空の shared_ptr を尋ねる。
// Asking an empty shared_ptr.
bool shared_starts_empty()
{
    std::shared_ptr<int> held;
    return static_cast<bool>(held);
}

// 空の unique_ptr を尋ねる。
// Asking an empty unique_ptr.
bool unique_starts_empty()
{
    std::unique_ptr<int> held;
    return static_cast<bool>(held);
}

// アダプタの大きさを尋ねる。空でも尋ねてよい。
// Asking an adaptor's size, which is allowed when empty.
int stack_size(std::stack<int>& s)
{
    return static_cast<int>(s.size());
}

// 終端のある文字列から探す。見つからなければ null を返す。
// Searching a terminated string; null comes back when not found.
const char* find_letter(const char* text)
{
    return std::strchr(text, 'a');
}
