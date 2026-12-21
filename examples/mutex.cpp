// ミューテックスの解放忘れとロック順序。
//
// lock / unlock は本体を持たない宣言なので、acquires / releases の注釈だけが
// 検証器に伝わる。注釈は include/proof_cpp_contract.h が annotate 属性へ展開する。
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
void forgot()
{
    a.lock();
    counter = counter + 1;
}

// 取得していないものを解放している。
void stray_unlock()
{
    a.unlock();
}

// 同じロックを二重に取得している。
void twice()
{
    a.lock();
    a.lock();
    a.unlock();
    a.unlock();
}

// 早期 return で解放を忘れる経路がある。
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
void order_ab()
{
    a.lock();
    b.lock();
    b.unlock();
    a.unlock();
}

// b → a の順で取る。order_ab と合わせるとデッドロックしうる。
void order_ba()
{
    b.lock();
    a.lock();
    a.unlock();
    b.unlock();
}
