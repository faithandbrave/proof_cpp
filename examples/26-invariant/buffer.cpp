// 型の不変条件。private メンバと公開メンバ関数の組に対して書く。
// A type invariant, written over the pair of private members and public members.
//
// メンバが互いに食い違う形は、関数ごとの契約では捉えられない。resize が len を
// 切り詰め忘れても、resize だけを見れば整合しているからである。不変条件を 1 つ
// 書けば、公開メンバ関数の入口で仮定し、出口で義務になる。private メンバは外から
// 壊せないので、公開メンバ関数を一通り検証すれば保たれる。
//
// Members that contradict each other escape a per-function contract: a resize
// that forgets to trim len is self-consistent when read on its own. One
// invariant is assumed at the entry of each public member function and becomes
// an obligation at its exit. Private members cannot be broken from outside, so
// verifying the public members once keeps it.
//
//   .venv/bin/python -m cirproof examples/26-invariant/buffer.cpp --all

class Buffer {
    int* data;
    int len;
    int cap;

public:
    int size() const;
    int capacity() const;
    int at(int i) const;
    void push(int v);
    // len を切り詰め忘れている。不変条件 len ≤ cap を壊す。
    // Forgets to trim len, breaking the invariant len ≤ cap.
    void shrink_broken(int n);

    // 不変条件は `this` だけでなく、引数で渡された同じ型のオブジェクトにも
    // 課される。壊れた Buffer が外に残るのは、this を壊したときと同じことで
    // ある。入口では仮定でき、出口では証明義務になる。
    // The invariant binds any object of the type passed in as an argument, not
    // just this. A broken Buffer left behind is a broken Buffer either way. It
    // may be assumed on entry and must be proved on exit.
    int slack_of(const Buffer& other) const;
    void wreck(Buffer& other) const;
};

int Buffer::size() const { return len; }

int Buffer::capacity() const { return cap; }

int Buffer::at(int i) const { return data[i]; }

void Buffer::push(int v) {
    data[len] = v;
    len = len + 1;
}

void Buffer::shrink_broken(int n) { cap = n; }

// other の不変条件 len ≤ cap を仮定できるので、引き算が負にならない。
// The invariant len <= cap on other may be assumed, so the subtraction stays
// non-negative.
int Buffer::slack_of(const Buffer& other) const { return other.cap - other.len; }

// 引数のほうの不変条件を壊している。
// Breaks the invariant on the argument.
void Buffer::wreck(Buffer& other) const { other.len = other.cap + 1; }
