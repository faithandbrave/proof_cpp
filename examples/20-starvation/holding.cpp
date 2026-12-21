// ロックを保持したまま待つこと。
// Waiting while holding a lock.
//
// スタベーション（どのスレッドもいつかは進む）は活性の性質で、反例が無限の実行に
// なるため、有限のパスを解く枠組みでは反証できない。扱うには公平性の仮定を置いた
// モデル検査が要る。ここで捉えるのは、それを招く構造のほうである。
// Starvation -- that every thread eventually proceeds -- is a liveness
// property: its counterexample is an infinite execution, which a framework
// solving finite paths cannot exhibit. Establishing it needs model checking
// under a fairness assumption. What is caught here is the structure that
// invites it.
//
// ロックを保持したまま待つと、そのあいだ他のスレッドはロックを取れない。待ち時間
// が呼び出し先の都合で決まるので、待たされる側には上限がない。
// While a lock is held, no other thread can take it. If the holder waits, how
// long the others wait is decided elsewhere, with no bound on it.
#include <mutex>
#include <thread>
#include <chrono>
#include <cstdio>

std::mutex m;
unsigned counter;
std::FILE* log_file;

// ロックを持ったまま眠っている。
// Sleeps while holding the lock.
void sleep_while_locked()
{
    m.lock();
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    counter = counter + 1;
    m.unlock();
}

// ロックを持ったまま入出力をしている。
// Performs I/O while holding the lock.
void io_while_locked()
{
    m.lock();
    counter = counter + 1;
    std::fputs("done\n", log_file);
    m.unlock();
}

// 入出力をロックの外へ出してある。
// The I/O is moved outside the lock.
void io_outside_lock()
{
    m.lock();
    counter = counter + 1;
    m.unlock();
    std::fputs("done\n", log_file);
}

// ロックを持ったまま、止まる保証のないループを回している。
// Loops while holding the lock, with no guarantee that it ends.
void loop_while_locked(int n)
{
    m.lock();
    for (int i = 0; i < n; ++i) {
        counter = counter + 1;
    }
    m.unlock();
}

// 測度を与えれば、ロックを保持する区間が有限だと証明できる。
// With a measure, the stretch over which the lock is held is proved finite.
void bounded_loop_while_locked(int n)
{
    m.lock();
    for (int i = 0; i < n; ++i) {
        counter = counter + 1;
    }
    m.unlock();
}
