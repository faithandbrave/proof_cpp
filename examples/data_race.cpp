// ロックで守るべき共有データへのアクセス。
//
// guarded_by を付けた変数は、そのロックを保持しているあいだだけ触ってよい。
// 注釈は ClangIR の cir.global に残るので、検証器が読み取れる。
struct Mutex {
    void lock() acquires(this);
    void unlock() releases(this);
};

Mutex m;

unsigned shared_counter guarded_by(m);
unsigned snapshot;

// ロックを取ってから触る。
void increment()
{
    m.lock();
    shared_counter = shared_counter + 1;
    m.unlock();
}

// ロックを取らずに読んでいる。
void racy_read()
{
    snapshot = shared_counter;
}

// ロックを手放したあとに触っている。
void after_unlock()
{
    m.lock();
    snapshot = shared_counter;
    m.unlock();
    shared_counter = 0;
}

// 早期 return の経路だけロックの外に出ている。
void conditional(int x)
{
    m.lock();
    if (x < 0) {
        m.unlock();
        shared_counter = 0;
        return;
    }
    shared_counter = shared_counter + 1;
    m.unlock();
}
