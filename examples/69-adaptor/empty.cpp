// コンテナアダプタの空のとき。
//
// 空の `stack` に `top` / `pop`、空の `queue` に `front` / `back` を呼ぶのは
// 未定義動作である（[stack.defn] / [queue.defn] の Preconditions）。アダプタは
// 中身のコンテナとは別の型なので、契約も別に書く必要がある。
//
// このカテゴリを足す途中で、任意の `priority_queue` について `size p ≡ 7` が
// 証明できる偽の証明が見つかった。記録の末尾にある詰め物
// （`pad !cir.array<!u8i x 7>`）を要素数として読んでいたためである。
//
// A container adaptor when it is empty.
//
// `top` / `pop` on an empty `stack` and `front` / `back` on an empty `queue`
// are undefined ([stack.defn] / [queue.defn], Preconditions). An adaptor is a
// different type from the container inside it, so it needs its own contracts.
//
// While adding this category, a false proof turned up: `size p ≡ 7` was
// provable for any `priority_queue`, because the padding at the end of the
// record (`pad !cir.array<!u8i x 7>`) was read as the element count.
//
//   .venv/bin/python -m cirproof examples/69-adaptor/empty.cpp --std c++23
#include <queue>
#include <stack>

// 空かどうかを確かめてから取る。通る。
// Checked for emptiness first, and it goes through.
int top_checked(const std::stack<int>& s)
{
    if (s.empty()) {
        return 0;
    }
    return s.top();
}

int front_checked(const std::queue<int>& q)
{
    if (q.empty()) {
        return 0;
    }
    return q.front();
}

// 確かめずに取る。反例になる。
// Taken unchecked: a counterexample comes out.
int top_unchecked(const std::stack<int>& s)
{
    return s.top();
}

void pop_unchecked(std::stack<int>& s)
{
    s.pop();
}

int back_unchecked(const std::queue<int>& q)
{
    return q.back();
}

int top_pq_unchecked(const std::priority_queue<int>& p)
{
    return p.top();
}

// 積んだ直後は空でないので、取れる。
// Just after pushing it is not empty, so it can be taken.
int push_then_top(std::stack<int>& s)
{
    s.push(42);
    return s.top();
}
