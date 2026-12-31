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
