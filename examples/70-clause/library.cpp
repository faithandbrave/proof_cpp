// 標準ライブラリの契約のうち、例のどれもが当てていなかった項目。
//
// 人が書ける節は 70-clause のほかの例で全部書いた。ライブラリの表にしか書けない
// 節も、項目ごとに見ると当たっていないものが残っていた。当たっていない契約は、
// 壊れても気づけない。
//
// Entries of the standard library's contracts that no example reached.
//
// The clauses a person can write are all written in the other examples here.
// Looking entry by entry, some of the clauses only the library's table can carry
// were still unreached. A contract nothing reaches can break unnoticed.
//
//   .venv/bin/python -m cirproof examples/70-clause/library.cpp --std c++17
#include <map>
#include <shared_mutex>

// `lower_bound` が返すイテレータは、終端かどうか分からない。確かめずに参照外し
// すると反例が出る（`sets_result_unknown`）。
// The iterator `lower_bound` returns is not known to be at the end or not.
// Dereferencing it unchecked is refuted (`sets_result_unknown`).
int lower_unchecked(const std::map<int, int>& m, int key)
{
    auto it = m.lower_bound(key);
    return it->second;
}

// 終端でないことを確かめてから参照外しする。通る。
// Checked against the end before dereferencing, and it goes through.
int lower_checked(const std::map<int, int>& m, int key)
{
    auto it = m.lower_bound(key);
    if (it == m.end()) {
        return 0;
    }
    return it->second;
}

// `try_lock_shared` は取れたかどうかを返す。取れたときだけ手放す
// （`tries_acquire`）。
// `try_lock_shared` returns whether it was taken, and it is let go only when it
// was (`tries_acquire`).
void try_shared_then_unlock(std::shared_mutex& m)
{
    if (m.try_lock_shared()) {
        m.unlock_shared();
    }
}

// 取れたかどうかを確かめずに手放す。持っていないものを手放すことになる。
// Let go without checking whether it was taken, so it lets go of what it does
// not hold.
void try_shared_unchecked(std::shared_mutex& m)
{
    m.try_lock_shared();
    m.unlock_shared();
}
