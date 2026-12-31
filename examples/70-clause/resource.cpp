// 資源の節を、人が書いた契約で使う。
//
// `acquires` / `releases` / `owns` / `blocking` は、標準ライブラリの表では
// 使っているが、例のどれもが人の契約として書いていなかった。書けるのに一度も
// 試していない節は、壊れても気づけない。ここで、効いていることを確かめる。
//
// Resource clauses written by hand.
//
// `acquires`, `releases`, `owns` and `blocking` are used in the standard
// library's table, but no example wrote one as a hand-written contract. A
// clause that can be written and is never tried can break unnoticed. Here it is
// shown to be in effect.
//
//   .venv/bin/python -m cirproof examples/70-clause/resource.cpp --std c++17
#include <mutex>

// 自分で取って自分で返す。入口と出口で持ち物が釣り合うので通る。
// Taken and given back here: the holdings balance at the way in and the way
// out, so it goes through.
void takes_and_gives(std::mutex& m)
{
    m.lock();
    m.unlock();
}

// 取ったまま返す。`acquires` に挙げてあるので、持ったまま返ってよい。
// Returns still holding it. Listed in `acquires`, so returning while holding is
// allowed.
void takes_only(std::mutex& m)
{
    m.lock();
}

// 取ったまま返るのに、挙げていない。持ち物が残っていると報告される。
// Returns holding it without listing it: the leftover holding is reported.
void takes_undeclared(std::mutex& m)
{
    m.lock();
}

// 呼び出し側から見ると、`acquires` を宣言した関数を呼べば持ち物が増える。
// `releases` を宣言した関数で返せば釣り合う。
// Seen from the caller, calling a function that declares `acquires` adds a
// holding, and one that declares `releases` gives it back.
void gives_back(std::mutex& m)
{
    m.unlock();
}

void through_helpers(std::mutex& m)
{
    takes_only(m);
    gives_back(m);
}

// 返す側だけを呼ぶ。持っていないものを返すことになる。
// Only the giving side is called, so it gives back what it does not hold.
void gives_without_taking(std::mutex& m)
{
    gives_back(m);
}

// `blocking` は、その資源が空くまで待つことを表す。
// `blocking` says it waits for the resource to free up.
void waits_for(std::mutex& m)
{
    m.lock();
    m.unlock();
}

// 別のロックを持ったまま、待つ操作を呼ぶ。待ち合わせとして報告される。
// Calls an operation that waits while holding another lock: reported as a wait.
void waits_while_holding(std::mutex& a, std::mutex& b)
{
    a.lock();
    waits_for(b);
    a.unlock();
}
