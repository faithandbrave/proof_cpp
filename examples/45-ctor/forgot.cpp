// 構築子が初期化し忘れたメンバ。
// A member the constructor forgot to initialise.
//
// 構築子の呼び出しは、ほかの呼び出しと同じように契約で置き換えられる。それだけ
// だと「呼び出し先が全部書いた」ことになり、初期化し忘れたメンバが見えなくなる。
// 構築子は本体が見えているので、どのメンバを書いたかを数え、書いていないメンバは
// 未初期化のまま残す。
// A call to a constructor is replaced by its contract, as any call is. That
// alone would mean the callee wrote all of it, and a forgotten member would
// disappear. The body of a constructor is visible, so the members it writes are
// counted and the rest are left uninitialised.
//
// 完全なオブジェクトの構築子は、基底部分の構築子を呼ぶだけの形で現れる。そこを
// 辿らないと何も分からないので、同じクラスの構築子への呼び出しは追う。
// The constructor for the complete object appears as a call to the constructor
// for the base object and nothing else, so a call to another constructor of the
// same class is followed.
//
// 読み出しが呼び出し先の中にあっても捕まる。呼び出し先の本体が見えていれば、
// どのメンバを読むかは分かる。
// It is caught even when the read is inside the callee: what members a callee
// reads is known when its body is visible.

struct Pair {
    int a_;
    int b_;
    Pair(int a) : a_(a) {}                  // b_ を初期化していない
    int sum() const { return a_ + b_; }
};

struct Both {
    int a_;
    int b_;
    Both(int a) : a_(a), b_(0) {}
    int sum() const { return a_ + b_; }
};

// 初期化し忘れたメンバを、そのまま読んでいる。
// The forgotten member is read directly.
int read_member()
{
    Pair p(1);
    return p.b_;
}

// 読んでいるのはメンバ関数の中。呼び出し側で捕まる。
// The read is inside a member function, and is caught at the call site.
int read_through_member()
{
    Pair p(1);
    return p.sum();
}

// 構築子で書いてから読んでいる。何も起きない。
// Written by the constructor before being read: nothing happens.
int both_initialised()
{
    Both b(1);
    return b.sum();
}

// 構築子のあとで代入してから読んでいる。初期化し忘れではない。
// Assigned after construction and then read: not a forgotten member.
int assigned_later()
{
    Pair p(1);
    p.b_ = 2;
    return p.sum();
}
