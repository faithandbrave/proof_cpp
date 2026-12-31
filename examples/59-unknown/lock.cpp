// 錠の状態について、知っていること以上を言っていないか。
// Not saying more about a lock than is known.
//
// 契約に書いた `locked` が、本体の `lock` / `unlock` とつながるようにした。
// つなぐのは知識を増やすことなので、増やしすぎると偽の証明になる。
// どれも「証明できない」が正しい。
//
// The `locked` written in a contract was made to meet the `lock` and `unlock`
// of the body. Connecting is adding knowledge, and adding too much is a false
// proof: every function here should fail to prove.
//
//   .venv/bin/python -m cirproof examples/59-unknown/lock.cpp --std c++17
#include <mutex>

std::mutex m;
int counter;

// (1) 外したのだから、持っていない。
// (1) Released, so not held.
void released()
{
    m.lock();
    counter = 1;
    m.unlock();
}

// (2) 取ったのだから、外れてはいない。
// (2) Taken, so not released.
void taken()
{
    m.lock();
    counter = 1;
}

// (3) 取れるとは限らない。try_lock が失敗した経路では持っていない。
// (3) It need not succeed: on the path where try_lock fails, it is not held.
bool attempted()
{
    if (m.try_lock()) {
        counter = 1;
        m.unlock();
        return true;
    }
    return false;
}
