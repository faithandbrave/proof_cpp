// 当てられなかった節は、黙って落とさずに伝える。
// A clause that could not be applied is reported, not dropped in silence.
//
// 契約は「書いたことが効く」ことが前提である。書き方を間違えた節を黙って
// 落とすと、書いた本人は効いているつもりのままになり、通らない理由が
// 分からない。効かなかったことと、その理由を出す。
//
// 状態の名前を 1 つ書く節（`sets` / `clears` / `returns` / `counts` /
// `swaps` / `copies`）に条件式を書いた場合は、読み込みの時点で行番号つきで
// 止まる。ここに残るのは、鍵の式を取る `inserts` / `removes` のように、
// 読み込みの時点では形だけで判断できないものである。
//
// A contract rests on what is written taking effect. Dropping a misspelt
// clause in silence leaves its author believing it works and with no way to
// see why nothing goes through, so what failed to apply is reported, with the
// reason.
//
// A clause that takes one name for a state is rejected at load time, with its
// line, when given a condition instead. What is left here is the kind whose
// shape alone cannot settle it at load time: `inserts` and `removes` take an
// expression for the key.
//
//   .venv/bin/python -m cirproof examples/60-effect/ignored.cpp --std c++17
struct Table {
    int* keys;
    int n;
};

void misspelt_remove(Table* t, int k);

void caller(Table* t, int k)
{
    misspelt_remove(t, k);
}

// 枠にメンバだけを挙げた場合。記憶域の単位で枠を見るので、メンバ 1 つに絞った
// 指定は当てられない。呼び出し側では未対応として止まるのに、本体のほうは何事も
// なく通っていた。いまは効いていないことを伝える。
// Listing only a member in the frame. The frame is seen in units of storage, so
// narrowing it to a single member cannot be applied. At the call site this stops
// as unsupported, while the body itself went through with nothing said. Now it
// says the clause is not in effect.
struct Pair {
    int x;
    int y;
};

void member_frame(Pair* p)
{
    p->x = 1;
    p->y = 2;
}

// 名前で挙げれば当たる。`modifies { p }` の `p` は、そのポインタが指す先を表す。
// Listed as a name it applies: the `p` of `modifies { p }` stands for what the
// pointer points at.
void whole_frame(Pair* p)
{
    p->x = 1;
    p->y = 2;
}

// 型の節が、どの型にも当たらない場合。名前を書き間違えると、不変条件を宣言した
// つもりのまま何も起きない。型の名前は CIR の型定義に残っているので、当たらない
// ことを報告できる（メンバの名前は残らないので、そちらは報告できない）。
// A type clause that matches no type. Misspell the name and nothing happens,
// though an invariant looks declared. A type's name is in CIR's type
// definitions, so not matching can be reported; a member's name is not, so that
// cannot be.
struct Holder {
    int count;
};

int count_of(const Holder* h)
{
    return h->count;
}
