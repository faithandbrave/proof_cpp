// C++ 標準ライブラリのロックを使う。
// Using the locks from the C++ standard library.
//
// std::mutex や std::lock_guard には注釈を書かない。規格が動作を定めているので、
// 検証器が既知の契約として持っている（cirproof/stdlib.py）。
// Nothing is annotated on std::mutex or std::lock_guard: the standard defines
// their behaviour, so the verifier carries those contracts itself
// (cirproof/stdlib.py).
#include <mutex>

std::mutex a;
std::mutex b;
unsigned counter;

// 手で lock / unlock する。
// Locking and unlocking by hand.
void manual()
{
    a.lock();
    counter = counter + 1;
    a.unlock();
}

// 解放を忘れている。
// The release is missing.
void manual_forgot()
{
    a.lock();
    counter = counter + 1;
}

// lock_guard が破棄のときに解放する。
// The lock_guard releases it on destruction.
void guarded()
{
    std::lock_guard<std::mutex> g(a);
    counter = counter + 1;
}

// 早期 return があっても、lock_guard なら解放される。
// Even with an early return, the lock_guard releases it.
void guarded_early_return(int x)
{
    std::lock_guard<std::mutex> g(a);
    if (x < 0) {
        return;
    }
    counter = counter + 1;
}

// 手で書くと、この経路で解放を忘れる。
// Written by hand, this path forgets the release.
void manual_early_return(int x)
{
    a.lock();
    if (x < 0) {
        return;
    }
    counter = counter + 1;
    a.unlock();
}

// a → b の順で取る。
// Acquires in the order a then b.
void order_ab()
{
    std::lock_guard<std::mutex> g1(a);
    std::lock_guard<std::mutex> g2(b);
    counter = counter + 1;
}

// b → a の順で取る。order_ab と合わせるとデッドロックしうる。
// Acquires b then a. Together with order_ab, a deadlock becomes possible.
void order_ba()
{
    std::lock_guard<std::mutex> g1(b);
    std::lock_guard<std::mutex> g2(a);
    counter = counter + 1;
}
