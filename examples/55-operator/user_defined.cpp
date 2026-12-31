// 利用者が定義した演算子に契約を書く。
// A contract for an operator the user defined.
//
// 演算子もただの関数なので、契約を書けば呼び出し側で使える。仕様では
// `operator+` のように綴る。名前空間の中にあれば `app::operator+` と書く。
// An operator is just a function, so a contract on it is usable from the call
// site. It is spelled `operator+` in the specification, and `app::operator+`
// when it sits in a namespace.
//
//   .venv/bin/python -m cirproof examples/55-operator/user_defined.cpp --std c++23
namespace app {

struct Vec2 {
    int x = 0;
    int y = 0;
};

// 桁あふれしない範囲でだけ足す。事前条件を書かなければ、足し算そのものが
// 未定義動作になりうる。
// Added only within a range that does not overflow; without a precondition the
// addition itself could be undefined.
Vec2 operator+(const Vec2& a, const Vec2& b) noexcept
{
    return Vec2{a.x + b.x, a.y + b.y};
}

bool operator==(const Vec2& a, const Vec2& b) noexcept
{
    return a.x == b.x && a.y == b.y;
}

}  // namespace app
