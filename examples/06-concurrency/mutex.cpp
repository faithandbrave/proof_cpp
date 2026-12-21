// ミューテックスの解放忘れとロック順序。
// Forgotten releases and lock ordering.
//
// lock / unlock は本体を持たない宣言なので、acquires / releases の注釈だけが
// 検証器に伝わる。注釈は include/proof_cpp_contract.h が annotate 属性へ展開
// する。
// lock and unlock have no body, so only the acquires / releases annotations
// reach the verifier. include/proof_cpp_contract.h expands them into annotate
// attributes.
struct Mutex {
    void lock() acquires(this);
    void unlock() releases(this);
};

Mutex a;
Mutex b;
unsigned counter;

void good()
{
    a.lock();
    counter = counter + 1;
    a.unlock();
}

// 解放を忘れている。
// The release is missing.
void forgot()
{
    a.lock();
    counter = counter + 1;
}

// 取得していないものを解放している。
// Releases something that was never acquired.
void stray_unlock()
{
    a.unlock();
}

// 同じロックを二重に取得している。
// Acquires the same lock twice.
void twice()
{
    a.lock();
    a.lock();
    a.unlock();
    a.unlock();
}

// 早期 return で解放を忘れる経路がある。
// One path returns early and forgets to release.
void early_return(int x)
{
    a.lock();
    if (x < 0) {
        return;
    }
    counter = counter + x;
    a.unlock();
}

// a → b の順で取る。
// Acquires in the order a then b.
void order_ab()
{
    a.lock();
    b.lock();
    b.unlock();
    a.unlock();
}

// b → a の順で取る。order_ab と合わせるとデッドロックしうる。
// Acquires b then a. Together with order_ab, a deadlock becomes possible.
void order_ba()
{
    b.lock();
    a.lock();
    a.unlock();
    b.unlock();
}
