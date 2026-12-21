// std::unique_lock のタグ付き構築。
// Tagged construction of std::unique_lock.
//
// defer_lock を渡した構築はロックを取らない。取ったものとして扱うと、ロックの
// 要る場所で要らないと判断してしまう。
// Construction with defer_lock does not take the lock. Treating it as taken
// would conclude that no lock is needed where one is.
#include <mutex>

std::mutex m;
unsigned shared_counter guarded_by(m);

// 構築しただけで、まだ取っていない。
// Constructed but not yet taken.
void deferred()
{
    std::unique_lock<std::mutex> lk(m, std::defer_lock);
    shared_counter = 1;
}

// lock() を呼んでから触っている。
// Takes the lock before touching it.
void deferred_then_locked()
{
    std::unique_lock<std::mutex> lk(m, std::defer_lock);
    lk.lock();
    shared_counter = 1;
}

// ふつうの構築は、その場で取る。
// Plain construction takes it there and then.
void locked_at_construction()
{
    std::unique_lock<std::mutex> lk(m);
    shared_counter = 1;
}
