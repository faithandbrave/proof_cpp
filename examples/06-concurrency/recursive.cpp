// 再帰ミューテックスと、ふつうのミューテックスの違い。
// Recursive mutexes against plain ones.
//
// std::recursive_mutex は同じスレッドが段を重ねて取得できる
// （[thread.mutex.recursive]/2）。取得した段数だけ unlock を呼ぶ必要がある。
// ふつうの std::mutex を二重に取得するのは事前条件違反で、自己デッドロックになる。
// A std::recursive_mutex may be acquired in additional levels by the same
// thread, and unlock must be called once per level. Acquiring a plain
// std::mutex twice violates its precondition and deadlocks against itself.
#include <mutex>

std::recursive_mutex rm;
std::mutex m;
unsigned counter;

// 段を重ねて取り、同じ数だけ手放している。
// Acquired in two levels and released twice.
void recursive_balanced()
{
    rm.lock();
    rm.lock();
    counter = counter + 1;
    rm.unlock();
    rm.unlock();
}

// 手放す回数が足りない。
// One release short.
void recursive_unbalanced()
{
    rm.lock();
    rm.lock();
    rm.unlock();
}

// ふつうのミューテックスを二重に取っている。
// A plain mutex acquired twice.
void plain_twice()
{
    m.lock();
    m.lock();
    m.unlock();
    m.unlock();
}
