// 構築子・破棄子・変換演算子に契約を書く。
// Contracts for a constructor, a destructor and a conversion operator.
//
// 仕様では、構築子は `Box::Box`、破棄子は `Box::~Box`、変換演算子は
// `Box::operator int` と綴る。構築子に事後条件を書いておけば、作った直後の
// 状態が呼び出し側に伝わる。
// In the specification a constructor is spelled `Box::Box`, a destructor
// `Box::~Box`, and a conversion operator `Box::operator int`. A postcondition on
// the constructor carries the state just after construction to the caller.
//
//   .venv/bin/python -m cirproof examples/56-ctor-spec/box.cpp --std c++23

struct Box {
    int v = 0;

    explicit Box(int x) noexcept : v(x) {}
    ~Box() noexcept {}

    int get() const noexcept { return v; }

    explicit operator int() const noexcept { return v; }
};

// 構築子の事後条件と `get` の事後条件が鎖になって、ここまで届く。
// The constructor's postcondition and `get`'s chain together and reach here.
int use_box(int x) noexcept
{
    Box b(x);
    return b.get();
}

// 変換演算子を通しても同じことが言える。
// The same holds through the conversion operator.
int use_conversion(int x) noexcept
{
    Box b(x);
    return static_cast<int>(b);
}
