#include "stack.hpp"

Stack::Stack(int* storage, int capacity)
    : data_(storage), cap_(capacity), len_(0)
{
}

int Stack::size() const
{
    return len_;
}

bool Stack::full() const
{
    return len_ == cap_;
}

void Stack::push(int value)
{
    data_[len_] = value;
    len_ = len_ + 1;
}

int Stack::pop()
{
    len_ = len_ - 1;
    return data_[len_];
}

// 構築してから、容量を確かめて積み、取り出す。構築子の事後条件が「要素数は 0」
// を伝え、`push` の事後条件が「1 増える」を伝えるので、どの呼び出しの事前条件も
// 満たせる。
// Builds one, checks the capacity, pushes and pops. The constructor's
// postcondition carries "the count is zero" and push's carries "one more", so
// every callee's precondition can be met.
int push_then_pop(int* storage, int capacity)
{
    Stack s(storage, capacity);
    if (s.full()) {
        return 0;
    }
    s.push(1);
    return s.pop();
}

// 容量を確かめずに 2 回積んでいる。1 回目は通るが、2 回目は容量が 1 のときに
// 領域の外へ書く。`push` の事前条件を満たさない。
// Pushes twice without checking the capacity. The first push is fine; the
// second writes past the region when the capacity is 1, breaking push's
// precondition.
int push_twice_unchecked(int* storage, int capacity)
{
    Stack s(storage, capacity);
    s.push(1);
    s.push(2);
    return s.size();
}
