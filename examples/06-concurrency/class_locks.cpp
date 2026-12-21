// クラスの中でのロックの追跡。どのメンバ関数がどのロックを取るかを、翻訳単位
// 全体で見てから順序を調べる。関数ひとつを見るだけでは分からないデッドロックが
// ここで出る。
// Tracking locks inside a class. Which member function takes which lock is
// collected over the whole translation unit before the order is checked, so
// deadlocks that no single function reveals show up here.
//
// どの関数も、どのスレッドから呼ばれうるものとして扱う。呼び出し側を限定して
// いないので、「複数のスレッドが、このクラスの関数を思い思いに呼ぶ」という
// 使われ方がそのまま検査の前提になる。
// Every function is treated as callable from any thread. Nothing narrows the
// callers, so "several threads calling this class's functions as they please"
// is exactly what the check assumes.

struct Mutex {
    void lock() acquires(this);
    void unlock() releases(this);
};

// ---- メンバを守るロック / A lock that guards a member ----------------------
//
// `n` は `m` を保持しているあいだだけ触ってよい。この宣言は counter.proof の
// 型の節に書く。メンバへの属性は ClangIR がまだ扱えないためである。
// `n` may be touched only while `m` is held. The declaration lives in the type
// section of counter.proof, because ClangIR cannot yet carry an attribute on a
// member.
//
// 先頭のメンバだけは、取得順序の表に `Counter::@0` と出る。CIR は先頭のメンバ
// へのアクセスにオフセットの計算を出さず、名前を読む手がかりが残らないためで
// ある。ロックを先頭に置かなければ、名前のまま出る。
// Only the first member shows up as `Counter::@0` in the order table: CIR emits
// no offset arithmetic for it, so there is nothing left to read the name from.
// Put the lock anywhere but first and the name comes through.
struct Counter {
    Mutex m;
    unsigned n;

    // ロックを取ってから触る。
    // Takes the lock first.
    void bump()
    {
        m.lock();
        n = n + 1;
        m.unlock();
    }

    // ロックを取らずに触っている。別のスレッドが bump を呼べば競合する。
    // Touches it without the lock. Racing with a concurrent bump.
    unsigned peek()
    {
        return n;
    }
};

// ---- 一段はさんだ取得順序 / An order with a call in between ----------------

Mutex left;
Mutex right;

// 契約を書かない補助関数。呼び出し側からは、中で何を取るかが見えない。
// A helper with no contract. The caller cannot see what it takes inside.
void touch_right()
{
    right.lock();
    right.unlock();
}

// left → right の順に取る。
// Takes left, then right.
void forward()
{
    left.lock();
    right.lock();
    right.unlock();
    left.unlock();
}

// right を取ったまま touch_right ではなく left を取る関数を呼ぶ。保持している
// ロックは right だけに見えるが、呼び先が left を取るので実質 right → left。
// forward と合わせると循環になる。
// Holds right and calls a function that takes left. The held set shows only
// right, but the callee takes left, so the real order is right then left.
// Together with forward that closes a cycle.
void take_left()
{
    left.lock();
    left.unlock();
}

void backward()
{
    right.lock();
    take_left();
    right.unlock();
}

// ---- 同じクラスの2つのオブジェクト / Two objects of the same class ---------
//
// 自分のロックと相手のロックを順に取る。別々のオブジェクトなので二重取得では
// ないが、2つのスレッドが逆の組で呼ぶと待ち合わせる。口座振替で有名な形で、
// 取得順序の表では `Account::guard → Account::guard` の自己ループになる。
// Takes its own lock and then the other object's. They are different objects,
// so this is no double lock, but two threads calling it with the pair swapped
// wait on each other. The order table shows it as a self-loop.
struct Account {
    unsigned balance;
    Mutex guard;

    void transfer(Account& to)
    {
        guard.lock();
        to.guard.lock();
        to.balance = to.balance + 1;
        balance = balance - 1;
        to.guard.unlock();
        guard.unlock();
    }

    // 相手のメンバを、相手のロックを取らずに読んでいる。自分のロックでは
    // 相手を守れない。guarded_by は `this` だけでなく、引数で渡された
    // オブジェクトにも効く。
    // Reads the other object's member without taking the other object's lock.
    // Its own lock guards nothing over there.
    unsigned peek_other(Account& to)
    {
        guard.lock();
        unsigned v = to.balance;
        guard.unlock();
        return v;
    }
};

// 本体を実体化させるために呼ぶ。
// Called so that the bodies are emitted.
void use(Counter& c, Account& x, Account& y)
{
    c.bump();
    c.peek();
    forward();
    backward();
    touch_right();
    x.transfer(y);
    x.peek_other(y);
}
