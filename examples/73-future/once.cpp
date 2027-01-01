// future から取り出せるのは 1 度だけ。
//
// `std::future::get` は共有状態を取り出してしまうので、2 度目は未定義動作である
// （[futures.unique.future]/の Preconditions: `valid()` が true）。`valid()` で
// 確かめれば、どちらの経路でも安全であることを示せる。
//
// `std::promise::get_future` と `std::async` は共有状態を持つ future を返す。
// そこから 1 度 `get` すると、もう持っていない。
//
// A future yields its value once.
//
// `std::future::get` takes the shared state away, so a second call is undefined
// (the precondition is that `valid()` is true). Checking `valid()` shows both
// paths to be safe.
//
// `std::promise::get_future` and `std::async` return a future that holds shared
// state. One `get` and it holds it no longer.
//
//   .venv/bin/python -m cirproof examples/73-future/once.cpp --std c++17
#include <future>

// promise から取った future は、1 度だけ取り出せる。
// A future taken from a promise yields once.
int from_promise()
{
    std::promise<int> p;
    std::future<int> f = p.get_future();
    p.set_value(7);
    return f.get();
}

// 2 度取り出す。2 度目は未定義動作なので反例が出る。
// Taken twice: the second is undefined, so a counterexample comes out.
int twice()
{
    std::promise<int> p;
    std::future<int> f = p.get_future();
    p.set_value(7);
    int a = f.get();
    int b = f.get();
    return a + b;
}

// 確かめてから取り出す。通る。
// Checked before taking, and it goes through.
int checked(std::future<int>& f)
{
    if (!f.valid()) {
        return 0;
    }
    return f.get();
}

// 確かめずに取り出す。持っているとは限らないので反例が出る。
// Taken unchecked: it may not hold state, so a counterexample.
int unchecked(std::future<int>& f)
{
    return f.get();
}

// 待ってから取り出す。`wait` は待つだけで、取り出しはしない。
// Waited for and then taken: `wait` only waits and does not take.
int wait_then_get()
{
    std::future<int> f = std::async([] { return 7; });
    f.wait();
    return f.get();
}
