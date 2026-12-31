// std::optional が値を持つかどうか。
// Whether a std::optional holds a value.
//
// 値を持たない optional への operator* は未定義動作である。検証器は「値を持つか」
// を状態として追い、has_value や operator bool での判定をその状態と結びつける。
// Dereferencing an optional that holds no value is undefined behaviour. The
// verifier tracks whether a value is held as a state, and ties the result of
// has_value or operator bool to that state.
#include <optional>

// 判定せずに参照外ししている。
// Dereferences without checking.
int unchecked(std::optional<int> o)
{
    return *o;
}

// 判定してから参照外ししている。
// Checks before dereferencing.
int checked(std::optional<int> o)
{
    if (o) {
        return *o;
    }
    return 0;
}

// has_value で判定しても同じ。
// Checking with has_value works the same way.
int checked_with_has_value(std::optional<int> o)
{
    if (o.has_value()) {
        return *o;
    }
    return 0;
}

// 判定の向きを取り違えている。
// The check is the wrong way round.
int inverted(std::optional<int> o)
{
    if (!o) {
        return *o;
    }
    return 0;
}

// 持っている値。
// The value held.
//
// 値を持っているかだけでなく、何を持っているかも追う。代入すると相手の状態を
// そのまま受け取るので、古い値が残ることはない。契約の無い関数を通したあとは
// 忘れる。
// Not only whether a value is held but what it is. Assignment takes over the
// other's state, so a stale value never survives, and it is forgotten after a
// call with no contract.
int kept() noexcept
{
    std::optional<int> o = 3;
    return *o;
}

int kept_negative() noexcept
{
    std::optional<int> o = -5;
    return *o;
}

int reassigned() noexcept
{
    std::optional<int> o = 3;
    o = 7;
    return *o;
}

// 空の optional を代入すれば、こちらも空になる。参照外しは未定義動作。
// Assigning an empty optional makes this one empty too; dereferencing is
// undefined.
int from_empty() noexcept
{
    std::optional<int> p;
    std::optional<int> o = 3;
    o = p;
    return *o;
}

// value_or は、値を持っていればその値を、持っていなければ渡した方を返す
// （[optional.observe]）。
// `value_or` returns the held value if there is one, and otherwise what was
// handed in.
int held_or(int fallback) noexcept
{
    std::optional<int> o = 3;
    return o.value_or(fallback);
}

int empty_or(int fallback) noexcept
{
    std::optional<int> o;
    return o.value_or(fallback);
}

// 自己代入では中身を失わない。相手から受け取るものが自分の持ち物だからである。
// Self-assignment does not lose the value: what comes from the other side is
// what this one already held.
#include <utility>

int self_assign() noexcept
{
    std::optional<int> o = 3;
    o = o;
    return *o;
}

// swap は入れ替えるだけなので、どちらも分からなくなることはない。メンバの
// `swap` でも `std::swap` でも同じ。
// A swap only exchanges, so neither side goes unknown -- the member `swap` and
// `std::swap` alike.
int after_swap() noexcept
{
    std::optional<int> a = 3;
    std::optional<int> b = 7;
    a.swap(b);
    return *a;
}

int after_std_swap() noexcept
{
    std::optional<int> a = 3;
    std::optional<int> b = 7;
    std::swap(a, b);
    return *a;
}

// 相手の状態が分かっていなくても、代入すれば同じ状態になる。分からないものを
// 別々の未知にしてしまうと、「受け取ったほうは値を持っていて、相手は持って
// いない」という組み合わせを解が選べてしまう。
// Even when the other side's state is unknown, an assignment makes them the
// same. Treating the unknown as two independent unknowns would let a solver pick
// "the one assigned to holds a value and the other does not".
void copy_into(std::optional<int>& dst, const std::optional<int>& src) noexcept
{
    dst = src;
}

// 空にしたあとは、値を持たないことが分かる。
// libc++ では `reset` が内部の基底クラスに置かれているので、そちらの綴りでも
// 契約に当たるようにしてある。当たらないと、空にしたのに「持つかもしれない」
// のままになる。
// After clearing, it is known to hold nothing. In libc++ `reset` sits on an
// internal base class, and the contract matches that spelling too; without it,
// a cleared optional would still be "might hold something".
bool empty_after_reset() noexcept
{
    std::optional<int> o(5);
    o.reset();
    return o.has_value();
}
