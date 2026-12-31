// 分からないものを、分からないまま置けているか。
// Keeping what is unknown unknown.
//
// 値渡しの構造体のメンバは、呼び出し側が何を入れたか分からない。分からない値に
// ついて何かを言えてしまったら、それは偽の証明である。ここに並ぶのは、どれも
// 「証明できない」が正しい形であり、通ってしまう日が来たら検証器が壊れている。
//
// 実際に一度壊した。値の分からないポインタに「大きさ不明の記憶域を指している」
// ことにして読めるようにしたところ、指す先を与えたことで「null ではない」と
// 言ったことになり、(3) と (4) が証明できてしまった。
//
// The members of a by-value struct hold whatever the caller put there. Saying
// anything about an unknown value would be a false proof: every function here
// should fail to prove, and the day one goes through, the verifier is broken.
//
// It was broken once. Letting an unknown pointer be read by handing it an
// unknown region to point at amounted to saying it is not null, and (3) and (4)
// went through.
//
//   .venv/bin/python -m cirproof examples/59-unknown/member.cpp --std c++17
struct View {
    int* p;
    int n;
};

// (1) 未知の整数のメンバを断定する。
// (1) Asserting the value of an unknown integer member.
int member_value(View v)
{
    return v.n;
}

// (2) 別々の未知を等しいとする。どちらも分からないが、分からないもの同士が
//     等しいわけではない。同じ記号で置いてしまうと通る。
// (2) Two separate unknowns taken as equal. Each is unknown, and that does not
//     make them the same; placing them as one symbol lets this through.
bool same_buffer(View a, View b)
{
    return a.p == b.p;
}

// (3) 未知のポインタの先へ書く。null かもしれないし、5 要素無いかもしれない。
// (3) Writing through an unknown pointer: it may be null, and it may not have
//     five elements.
void write_through(View v)
{
    v.p[5] = 1;
}

// (4) 未知のポインタの先を読んで、値を断定する。
// (4) Reading through an unknown pointer and asserting the value.
int read_through(View v)
{
    return v.p[0];
}
