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

// 多重継承。2 つめ以降の基底を通して呼ぶと、`this` をずらしてから本体へ渡す
// 中継が仮想関数表に並ぶ（`_ZThn8_...`）。表は基底の部分オブジェクトごとの組に
// 分かれるので、組ごとに突き合わせて上書きの対応をとる。
// Multiple inheritance. Calling through the second base and beyond goes via a
// thunk in the virtual table that shifts `this` before reaching the body
// (`_ZThn8_...`). The table is split into one group per base subobject, and the
// overrides are matched group by group.
struct Named {
    virtual int tag() const { return 0; }
};

struct Sized {
    virtual int bytes() const { return 1; }
};

// 2 つめの基底の契約も、上書きしている実装の証明義務になる。
// The contract of the second base becomes a proof obligation of its override
// as well.
struct Record : Named, Sized {
    int tag() const override { return 7; }
    int bytes() const override { return 0; }   // Sized::bytes の契約を破る
};

int bytes_of(Sized* s)
{
    return s->bytes();
}

int record_bytes()
{
    Record r;
    return bytes_of(&r);
}

// 仮想継承。基底の部分オブジェクトが `"Base.base"` という別の型として現れ、
// 自分で仮想関数を持つクラスは先頭に vptr を置く。どちらも読み飛ばして基底の
// 並びを拾うので、基底の契約は仮想継承でも上書きに届く。
// Virtual inheritance. The base subobject appears as a separate type named
// `"Base.base"`, and a class with virtual functions of its own puts a vptr
// first. Both are read past to find the bases, so the base's contract reaches
// the override under virtual inheritance as well.
struct Reading {
    int value_;
    virtual int read() const { return value_; }
};

// 仮想基底の契約を引き継ぐ。
// Inherits the contract of the virtual base.
struct Scaled : virtual Reading {
    int read() const override { return 5; }
};

int read_twice(Reading* r)
{
    return r->read() * 2;
}

// 仮想基底へ変換してから渡す。基底までの差は仮想関数表の中に置かれるので、
// `this` から vptr を読み、その手前の欄を引いてから足す形になる。この検証器は
// 基底の部分オブジェクトを同じ記憶域の同じ場所として扱うので（非仮想の基底と
// 同じ扱い）、その差は 0 として読む。
// Converted to the virtual base before being handed over. The distance to the
// base is held inside the virtual table, so the vptr is read from `this`, a
// slot before it is fetched, and the two are added. A base subobject is treated
// as the same place in the same storage here, exactly as a non-virtual base is,
// so that distance is read as zero.
int scaled_reading()
{
    Scaled s;
    s.value_ = 1;
    return read_twice(&s);
}

// 抽象基底の参照を通した呼び出しは、行き先を 1 つに決められない。派生クラスが
// 何であれ正しくなければならないからである。関数ごと諦めるのではなく、契約の
// 無い関数を呼んだのと同じ扱いにして先へ進み、確かめていないことを伝える。
// A call through a reference to an abstract base cannot be resolved to one
// target, since it has to hold for whatever the derived class is. Rather than
// give up on the function, it is treated like a call with no contract and the
// report says what was not checked.
struct Abstract {
    virtual ~Abstract() = default;
    virtual int value() const noexcept = 0;
};

int through_abstract(const Abstract& a) noexcept
{
    return a.value();
}

// 範囲外のオブジェクトへの仮想呼び出し。vptr を読むところで範囲を見ないと、
// 検証条件が 1 つも作られないまま「証明できた」になる。
// A virtual call on an object out of range. Without checking the range where
// the vptr is read, not one verification condition is raised and it comes out
// as proved.
struct Counted
{
    virtual int value() const { return 1; }
    virtual ~Counted() = default;
};

struct Doubled : Counted
{
    int value() const override { return 2; }
};

int call_past_the_end()
{
    Doubled items[4];
    Counted* p = items;
    return (p + 4)->value();
}

int call_within_range()
{
    Doubled items[4];
    Counted* p = items;
    return (p + 3)->value();
}
