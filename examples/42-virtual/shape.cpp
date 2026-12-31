// 仮想呼び出しと、基底の契約の引き継ぎ。
// Virtual calls, and inheriting the contract of the base.
//
// 仮想呼び出しの行き先は、動的な型が決まるまで分からない。そこで呼び出し側に
// 対しては、静的な型に書かれた契約だけを使って要約する。要約が嘘にならないよう、
// 上書きしている実装には基底の契約を証明義務として課す。
// 基底の型を通して呼べば基底に書いたとおりに振る舞う、という保証（振る舞いの
// 部分型、リスコフの置換原則）を、このふたつの組で作る。
//
// 事前条件は基底のものだけを仮定する。派生が自分の事前条件を足して強めることは
// できない。基底の型を通して呼ぶ側には、その条件が見えないからである。
//
// Where a virtual call goes is not known until the dynamic type is. For the
// caller it is therefore summarised by the contract written on the static type
// alone, and so that this summary cannot be a lie, every overriding
// implementation carries the base's contract as an obligation. The two together
// give the guarantee that calling through the base type behaves as the base
// says - behavioural subtyping, the Liskov substitution principle.
//
// Only the base's precondition is assumed: an override cannot strengthen it,
// because a caller holding the base type cannot see the stronger condition.

struct Shape {
    virtual int area() const { return 0; }
    virtual ~Shape() = default;
};

// 契約を満たす派生。面積は 0 以上 10000 以下に収まる。
// An override that keeps the contract: the area stays between 0 and 10000.
struct Square : Shape {
    explicit Square(int side) : side_(side) {}
    int area() const override { return side_ * side_; }
    int side_;
};

// 契約を破る派生。負の面積を返す。
// An override that breaks it: a negative area.
struct Broken : Shape {
    int area() const override { return -1; }
};

// 呼び出し側は、どの実装が走るか知らないまま、基底の契約を使える。
// The caller may use the base's contract without knowing which implementation
// runs.
int double_area(Shape* s)
{
    return s->area() * 2;
}

// 実体を作って渡す。仮想関数表は、オブジェクトを作るコードがあって初めて
// ClangIR に現れる。
// Objects are built and handed over: a vtable reaches ClangIR only once there is
// code that creates one.
int square_area(int side)
{
    Square s(side);
    return double_area(&s);
}

int broken_area()
{
    Broken b;
    return double_area(&b);
}
