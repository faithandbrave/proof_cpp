// 照合表にあって、例のどれも当てていなかった契約（ロック）。
//
// `std::adopt_lock` は「すでに取ってあるロックを引き継ぐ」という印である。
// `unique_lock::unlock` は途中で手放し、`shared_mutex::lock_shared` は共有で取る。
//
// Contracts in the table that no example reached (locks).
//
// `std::adopt_lock` says the lock is already held and is being taken over.
// `unique_lock::unlock` lets go partway, and `shared_mutex::lock_shared` takes
// it in shared mode.
//
//   .venv/bin/python -m cirproof examples/76-reach/locks.cpp --std c++17
#include <mutex>
#include <shared_mutex>

// 自分で取ってから引き継ぐ。ガードが抜けるときに手放すので、釣り合う。
// Taken by hand and then adopted: the guard lets go on the way out, so it
// balances.
void adopts(std::mutex& m)
{
    m.lock();
    std::lock_guard<std::mutex> g(m, std::adopt_lock);
}

// 引き継ぐと言いながら取っていない。持っていないものを手放すことになる。
// Says it adopts without having taken it, so it lets go of what it does not
// hold.
void adopts_without_taking(std::mutex& m)
{
    std::lock_guard<std::mutex> g(m, std::adopt_lock);
}

// 途中で手放す。ガードは二重に手放さない。
// Let go partway; the guard does not let go twice.
void unlocks_early(std::mutex& m)
{
    std::unique_lock<std::mutex> g(m);
    g.unlock();
}

// 共有で取って、共有で手放す。
// Taken shared and given back shared.
void shared_round_trip(std::shared_mutex& m)
{
    m.lock_shared();
    m.unlock_shared();
}

// 共有で取ったまま返る。宣言していないので報告される。
// Returns still holding it in shared mode, which is reported as undeclared.
void shared_keeps(std::shared_mutex& m)
{
    m.lock_shared();
}
