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

// try_lock は取れたかどうかが戻り値で決まる。取れた道と取れなかった道の両方を
// 見るので、戻り値を確かめてから解放する形だけが通る。
// Whether a `try_lock` succeeded is decided by its result. Both the path where
// it did and the path where it did not are examined, so only checking the
// result before unlocking goes through.
void try_checked() noexcept
{
    if (m.try_lock()) {
        m.unlock();
    }
}

// 取れたかどうかを見ずに解放している。取れていなければ、握っていないものを
// 解放することになる。
// Unlocked without checking: on the path where it was not taken, this unlocks
// something not held.
void try_unchecked() noexcept
{
    m.try_lock();
    m.unlock();
}

// 取れたのに解放していない。
// Taken and not released.
void try_forgotten() noexcept
{
    if (m.try_lock()) {
    }
}

// try_to_lock も、取れたかどうかが構築のあとに分かる。`owns_lock()` を確かめて
// から触る形だけが通る。
// With `try_to_lock` too, whether it was taken is known after construction. Only
// checking `owns_lock()` before touching the data goes through.
void try_to_lock_checked()
{
    std::unique_lock<std::mutex> lk(m, std::try_to_lock);
    if (lk.owns_lock()) {
        shared_counter = 1;
    }
}

// 確かめずに触っている。取れていなければロックなしのアクセスになる。
// Touched without checking: on the path where it was not taken, this is an
// access with no lock held.
void try_to_lock_unchecked()
{
    std::unique_lock<std::mutex> lk(m, std::try_to_lock);
    shared_counter = 1;
}

// release() は所有を外すだけで、ロックは解放しない
// （[thread.lock.unique.mod]）。握っていたロックは返したポインタが指すので、
// 受け取った側が解放する責任を負う。
// `release()` hands over ownership without unlocking. The lock it held is what
// the returned pointer points at, so the responsibility to unlock moves to
// whoever took it.
void released_then_unlocked() noexcept
{
    std::unique_lock<std::mutex> lk(m);
    std::mutex* raw = lk.release();
    raw->unlock();
}

// 所有を外したまま解放していない。握りっぱなしになる。
// Ownership handed over and never released: the lock stays held.
void released_and_left() noexcept
{
    std::unique_lock<std::mutex> lk(m);
    std::mutex* raw = lk.release();
    (void)raw;
}

// 契約に `locked` と書いて、錠の状態を言う。
// 錠を持っているかどうかは旗ではなく資源の表に記録している。仕様の側だけ旗を
// 読んでいると、`m.lock()` と契約の `locked m` が別々のものになり、つながらない。
// Saying in a contract whether a lock is held. That state lives in the table of
// resources, not in a flag; reading a flag on the specification side alone
// would make `m.lock()` and the `locked m` of a contract two separate things.
void lock_then_release() noexcept
{
    m.lock();
    shared_counter = 1;
    m.unlock();
}
