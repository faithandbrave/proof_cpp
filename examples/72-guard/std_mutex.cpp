// `std::mutex` で守ったメンバ。
//
// `guarded_by` は、宣言だけの Mutex では効いていたが、`std::mutex` では効いて
// いなかった。ロックを取っていても競合として報告される。つまり、実際に書く形
// では使いものにならなかった。
//
// 原因は綴りの食い違いである。先頭のメンバを指す呼び名は、中に触れるものが
// あれば `this.m`、無ければ `this+0` になる。`std::mutex` は中に触れるので
// 前者、宣言だけの Mutex は後者になり、片方しか見ていなかった。
//
// A member guarded by a `std::mutex`.
//
// `guarded_by` worked with a Mutex that was only declared, but not with a
// `std::mutex`: an access was reported as a race even while the lock was held,
// making it useless in the form anyone would write.
//
// The cause was a difference in spelling. The name for the first member is
// `this.m` when something touches inside it and `this+0` when nothing does. A
// `std::mutex` is the former and a declared-only Mutex the latter, and only one
// of the two was looked at.
//
//   .venv/bin/python -m cirproof examples/72-guard/std_mutex.cpp --std c++17
#include <mutex>

struct Counter {
    std::mutex m;
    int value;

    int read_by_hand();
    int read_by_guard();
    int peek();
};

// 自分でロックを取って返す。通る。
// Takes and gives back the lock itself, and it goes through.
int Counter::read_by_hand()
{
    m.lock();
    int v = value;
    m.unlock();
    return v;
}

// `std::lock_guard` で取る。こちらも通る。
// Taken with `std::lock_guard`, and this goes through too.
int Counter::read_by_guard()
{
    std::lock_guard<std::mutex> g(m);
    return value;
}

// 取らずに触る。ほかのスレッドが書き換えていれば競合になる。
// Touched without taking it: a race if another thread is writing.
int Counter::peek()
{
    return value;
}

// 引数で受け取った先でも同じである。
// The same holds through a pointer argument.
int read_free(Counter* c)
{
    std::lock_guard<std::mutex> g(c->m);
    return c->value;
}

int peek_free(Counter* c)
{
    return c->value;
}
