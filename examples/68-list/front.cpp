// 連結リストの先頭と末尾。
//
// 空の列に対する `front` / `back` は未定義動作である（[sequence.reqmts]）。
// `vector` や `deque` には契約があったが、`list` と `forward_list` には無く、
// 空かもしれないリストの `front()` が通っていた。契約の当たる型を操作ごとに
// 並べてみて気づいた。`forward_list` に `back` は無いので、そちらは入れていない。
//
// The front and the back of a linked list.
//
// `front` and `back` on an empty sequence are undefined ([sequence.reqmts]).
// `vector` and `deque` had the contract while `list` and `forward_list` did
// not, so `front()` on a possibly empty list went through. Laying the types out
// against the operations is what showed it. A `forward_list` has no `back`, so
// that one is left out.
//
//   .venv/bin/python -m cirproof examples/68-list/front.cpp --std c++23
#include <forward_list>
#include <list>

// 空かどうかを確かめてから取る。通る。
// Checked for emptiness first, and it goes through.
int guarded_list(const std::list<int>& l)
{
    if (l.empty()) {
        return 0;
    }
    return l.front();
}

int guarded_fl(const std::forward_list<int>& f)
{
    if (f.empty()) {
        return 0;
    }
    return f.front();
}

// 確かめずに取る。空かもしれないので反例になる。
// Taken unchecked: it may be empty, so a counterexample comes out.
int unguarded_list(const std::list<int>& l)
{
    return l.front();
}

int unguarded_back(const std::list<int>& l)
{
    return l.back();
}

// イテレータでも同じことが言える。連結リストのイテレータは `__wrap_iter` では
// 別の型なので、参照外しと前進の契約に綴りを足してある。
// The same holds through an iterator. A linked list's iterator is a different
// type from `__wrap_iter`, so its spelling was added to the contracts for
// dereferencing and advancing.
int deref_begin(const std::list<int>& l)
{
    return *l.begin();
}

int guarded_begin(const std::list<int>& l)
{
    if (l.empty()) {
        return 0;
    }
    return *l.begin();
}

// イテレータで端から端まで歩く。比較の契約にも綴りを足したので、契約の無い
// 呼び出しが残らない。
// Walking from end to end with an iterator. The spelling was added to the
// comparison contracts too, so no contract-less call is left.
int walk(const std::list<int>& l)
{
    int last = 0;
    for (auto it = l.begin(); it != l.end(); ++it) {
        last = *it;
    }
    return last;
}

// 1 つ進めた先は、要素が 1 つなら終端である。反例が出る。
// One step on is the end when there is a single element: a counterexample.
int one_past(const std::list<int>& l)
{
    auto it = l.begin();
    ++it;
    return *it;
}
