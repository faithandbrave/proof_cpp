// 共用体。
// Unions.
//
// 共用体のメンバは記憶域を共有していて、値を持つのはいちどに 1 つだけである。
// 活性でないメンバを読み出すと動作は未定義になる（[class.union]/2）。書き込んだ
// メンバを覚えておき、読み出しのたびに照合する。
//
// 型を読み替えて読む書き方（type punning）が C では許されていても、C++ では
// 未定義動作である。コンパイラがその読み出しを前提に最適化するので、動いている
// ように見えても止まる保証はない。
//
// The members of a union share their storage, and only one of them holds a
// value at a time; reading one that is not active has undefined behaviour
// ([class.union]/2). The member written to is remembered and checked against
// every read. Type punning, allowed in C, is undefined in C++: the compiler
// optimises on the assumption that it does not happen, so code that appears to
// work carries no guarantee that it keeps working.
#include <cstdint>

union Value {
    int i;
    float f;
};

// 書いたメンバを読む。これは正しい。
// Reading the member that was written: correct.
int round_trip(int v)
{
    Value u;
    u.i = v;
    return u.i;
}

// 書いたのとは別のメンバを読む。未定義動作である。
// Reading a member other than the one written: undefined behaviour.
int punned()
{
    Value u;
    u.f = 1.5f;
    return u.i;
}

// 標識つきの共用体。どちらが活性かを自分で持ち、その通りに読む。
// A tagged union: which member is active is carried alongside, and read
// accordingly.
struct Tagged {
    int tag;  // 0: i, 1: f
    Value value;
};

int integer_of(int v)
{
    Tagged t;
    t.tag = 0;
    t.value.i = v;
    if (t.tag == 0) {
        return t.value.i;
    }
    return 0;
}

// 契約の無い関数を通したあとは、どのメンバが活性か分からなくなる。黙って通すと
// 別のメンバを書かれていても気づけないので、確かめていないことを未検証として
// 出す。
// After a call with no contract, which member is active is no longer known.
// Letting it through quietly would miss the callee having written another
// member, so the fact that it was not established is reported as a gap.
void opaque(Value* v);

int after_opaque(Value* v)
{
    v->i = 1;
    opaque(v);
    return v->i;
}
