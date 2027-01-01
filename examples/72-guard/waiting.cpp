// 待ち合わせとアトミック。
//
// `std::condition_variable::wait` と `std::atomic` の契約は照合表にあるのに、
// 例のどれも当てていなかった。当たっていない契約は、壊れても気づけない。
//
// Waiting, and atomics.
//
// The contracts for `std::condition_variable::wait` and `std::atomic` were in
// the table with no example reaching them. A contract nothing reaches can break
// unnoticed.
//
//   .venv/bin/python -m cirproof examples/72-guard/waiting.cpp --std c++17
#include <atomic>
#include <condition_variable>
#include <mutex>

struct Shared {
    std::mutex m;
    std::condition_variable cv;
    int ready;
};

// そのロックだけを持って待つ。`wait` は待っているあいだロックを手放すので、
// これは正しい形である。
// Waits holding only that lock. `wait` lets go of it while waiting, so this is
// the right shape.
void waits(Shared* s)
{
    std::unique_lock<std::mutex> g(s->m);
    s->cv.wait(g);
}

// 別のロックを持ったまま待つ。そちらは手放されないので、ほかのスレッドが待た
// され続ける。
// Waits while holding another lock, which is not let go, leaving other threads
// waiting.
void waits_holding(Shared* s, std::mutex& other)
{
    std::lock_guard<std::mutex> h(other);
    std::unique_lock<std::mutex> g(s->m);
    s->cv.wait(g);
}

struct Mixed {
    std::mutex m;
    std::atomic<int> hits;
    int total;
};

// アトミックでないメンバを、ロックを取らずに触る。反例が出る。隣にアトミックな
// メンバがあっても、こちらが見逃されることはない。
// Touches the non-atomic member without the lock: a counterexample. An atomic
// member next to it does not let this one slip by.
int peek_total(Mixed* x)
{
    return x->total;
}

// アトミックなメンバは、ロックなしで触ってよい。
// An atomic member may be touched without the lock.
int peek_hits(Mixed* x)
{
    return x->hits.load();
}

int read_total(Mixed* x)
{
    std::lock_guard<std::mutex> g(x->m);
    return x->total;
}
