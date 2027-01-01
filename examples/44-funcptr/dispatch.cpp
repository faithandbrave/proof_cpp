// 関数ポインタとメンバ関数ポインタ。
// Pointers to functions and to member functions.
//
// 呼び出しの行き先が変数に入っていても、その変数に何が入ったかを追えていれば、
// 行き先の契約がそのまま使える。入れた先が局所変数でも、構造体のメンバでも、
// 条件で選んだあとでも変わらない。
// Even when the target of a call sits in a variable, the target's contract is
// used as it is, as long as what went into that variable is followed: a local,
// a member of a struct, or the result of a choice all behave the same.
//
// 行き先が追えないとき（引数で受け取った関数ポインタなど）は、契約の無い関数を
// 呼んだのと同じ扱いになる。null を呼べば未定義動作として捕まる。
// When the target cannot be followed — a function pointer taken as a parameter,
// say — it is treated as a call to a function with no contract. Calling a null
// one is caught as undefined behaviour.

int add_one(int x) { return x + 1; }
int add_two(int x) { return x + 2; }

struct Counter {
    int n_;
    int get() const { return n_; }
    int twice() const { return n_ * 2; }
};

struct Handler {
    int (*fn)(int);
    int bias_;
};

// 変数に入れた行き先。契約は `add_one` のものがそのまま効く。
// A target put into a variable: the contract of `add_one` applies as it is.
int through_pointer(int x)
{
    int (*f)(int) = &add_one;
    return f(x);
}

// 条件で選んだ行き先。経路ごとに行き先が決まるので、どちらの契約も使える。
// A target chosen by a condition. Each path settles on one target, so both
// contracts are available.
int chosen(int x, bool pick)
{
    int (*f)(int) = pick ? &add_one : &add_two;
    return f(x);
}

// 構造体のメンバに入れた行き先。コールバックを持つ型のよくある形。
// A target put into a member of a struct: the usual shape of a type that
// carries a callback.
int callback_field(int x)
{
    Handler h;
    h.fn = &add_one;
    h.bias_ = 2;
    return h.fn(x) + h.bias_;
}

// メンバ関数ポインタ。Itanium ABI では {関数の番地, this の調整} の組になる。
// A pointer to member function. Under the Itanium ABI it is the pair
// {address of the function, adjustment of this}.
int pick_member(const Counter& c, bool big)
{
    int (Counter::*m)() const = big ? &Counter::twice : &Counter::get;
    return (c.*m)();
}

// null の関数ポインタを呼んでいる。
// A null function pointer is called.
int call_null(int x)
{
    int (*f)(int) = nullptr;
    return f(x);
}

// 仮想関数を指すメンバ関数ポインタ。AArch64 の Itanium ABI では、組の調整の側の
// 低い 1 ビットが立ち、もう一方には関数の番地ではなく仮想関数表の中の位置が入る。
// 呼び出しは `this` から vptr を読み、その位置を足して行き先を引く形になる。
// A pointer to a virtual member function. Under the Itanium ABI on AArch64 the
// low bit of the adjustment is set, and the other half holds not the address of
// the function but a position inside the virtual table. The call reads the vptr
// from `this` and adds that position to reach the target.
struct Tagged {
    int n_;
    virtual int kind() const { return 1; }
};

// 行き先は静的な型の表から引く。動的な型は分からないので、基底に書かれた契約
// だけで要約する（ふつうの仮想呼び出しと同じ扱い）。
// The target is read from the table of the static type. The dynamic type is
// unknown, so it is summarised by the contract written on the base, exactly as
// an ordinary virtual call is.
int virtual_member(const Tagged& t)
{
    int (Tagged::*m)() const = &Tagged::kind;
    return (t.*m)();
}

// 仮想関数表は、オブジェクトを作るコードがあって初めて ClangIR に現れる。
// A virtual table reaches ClangIR only once there is code that creates an
// object.
int tagged_kind()
{
    Tagged t;
    t.n_ = 0;
    return virtual_member(t);
}

// 行き先の分からない関数ポインタを呼んだあとは、届く記憶域について知っていた
// ことを捨てる。呼び出し先が何をするか分からないので、書いた値が残っていると
// は言えない。捨てるのをやめると、ここで偽の証明が通るようになる。
// After calling a function pointer whose target is unknown, what was known about
// the storage it can reach is discarded: there is no saying the value written is
// still there. Stop discarding and a false proof goes through here.
int written_then_called(int* p, void (*f)(int*))
{
    *p = 7;
    f(p);
    return *p;
}

int written_without_call(int* p)
{
    *p = 7;
    return *p;
}
