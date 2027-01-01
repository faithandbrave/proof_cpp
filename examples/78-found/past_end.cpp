// 探した結果を、確かめずに参照外しする。
//
// `std::find` は見つからなければ末尾を返す。その位置を参照外しするのは未定義
// 動作である（[algorithms.requirements]）。
//
// コンテナのイテレータで渡せば捕まる。返ってきたものに「終端かどうか分からない」
// という旗が付き、`operator*` がそれを事前条件として見るからである。
//
// 生のポインタで渡すと捕まらない。参照外しは `operator*` の呼び出しではなく
// ただの読み出しになり、旗を見る場所が無い。報告には「参照外しの前に末尾と
// 比べること」と出るが、判定は「証明できた」になってしまう。
//
// Dereferencing the result of a search without checking it.
//
// `std::find` returns the end when it finds nothing, and dereferencing there is
// undefined ([algorithms.requirements]).
//
// Passed container iterators, it is caught: what comes back carries a flag
// saying it is not known to be at the end, and `operator*` reads that as a
// precondition.
//
// Passed raw pointers, it is not: dereferencing is a plain load rather than a
// call to `operator*`, so there is nowhere to read the flag. The report does say
// to compare against the end first, but the verdict comes out as proved.
//
//   .venv/bin/python -m cirproof examples/78-found/past_end.cpp --std c++17
#include <algorithm>
#include <vector>

// イテレータで渡し、確かめずに参照外しする。反例が出る。
// Iterators, dereferenced unchecked: a counterexample.
int unchecked_iterator(std::vector<int>& v, int x)
{
    auto it = std::find(v.begin(), v.end(), x);
    return *it;
}

// 末尾と比べてから参照外しする。通る。
// Compared against the end first, and it goes through.
int checked_iterator(std::vector<int>& v, int x)
{
    auto it = std::find(v.begin(), v.end(), x);
    if (it == v.end()) {
        return 0;
    }
    return *it;
}

// 生のポインタで渡す。こちらは捕まらない。比べてある形と区別が付かない。
// Raw pointers: this one is not caught, and cannot be told apart from the form
// that does compare.
int unchecked_pointer(int x)
{
    int a[4] = {1, 2, 3, 4};
    int* p = std::find(a, a + 4, x);
    return *p;
}

int checked_pointer(int x)
{
    int a[4] = {1, 2, 3, 4};
    int* p = std::find(a, a + 4, x);
    if (p == a + 4) {
        return 0;
    }
    return *p;
}
