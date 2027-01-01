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
#include <any>
#include <bitset>
#include <chrono>
#include <cstring>
#include <functional>
#include <initializer_list>
#include <map>
#include <memory>
#include <queue>
#include <optional>
#include <stack>
#include <thread>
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

// 取り出す型が合っていれば投げない（投げうることだけを言う契約なので、
// `throws { true }` で受ける）。
// Casting to the type held does not throw; the contract only says it may.
int any_as_int(std::any& held)
{
    return std::any_cast<int>(held);
}

// 範囲内の添字。
// An index in range.
bool third_bit(std::bitset<8>& bits)
{
    return bits.test(3);
}

// 時間の長さを数える。
// Counting a duration.
long five_milliseconds()
{
    std::chrono::milliseconds span{5};
    return span.count();
}

// 空の function を尋ねる。呼ばなければ未定義動作は無い。
// Asking an empty function: not calling it is no undefined behaviour.
bool callable_starts_empty()
{
    std::function<int()> action;
    return static_cast<bool>(action);
}

// 空でない初期化子並びの先頭。
// The first of a non-empty initializer list.
int first_of(std::initializer_list<int> values)
{
    return *values.begin();
}

// 持っていない鍵を消してもよい。
// Erasing a key not held is allowed.
void erase_one(std::map<int, int>& m)
{
    m.erase(1);
}

// 空でないアダプタの末尾と取り出し。
// The back and the pop of a non-empty adaptor.
int queue_back(std::queue<int>& q)
{
    return q.back();
}

void stack_pop(std::stack<int>& s)
{
    s.pop();
}

// 少し待つ。ロックを持っていなければ咎めない。
// Waiting a little, which is not faulted while holding no lock.
void wait_a_moment()
{
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
}

// `nullopt` から作る。値は入っていない。
// Built from `nullopt`: no value is held.
bool built_from_nullopt()
{
    std::optional<int> value = std::nullopt;
    return value.has_value();
}

// まだ構築していない領域へ、個数ぶんを作る。大きさを書いてあるので収まる。
// Constructing a count of objects in raw storage, which fits: the size is given.
void build_four(int* p)
{
    std::uninitialized_fill_n(p, 4, 0);
}
