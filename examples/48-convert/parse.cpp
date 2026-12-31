// 文字列から数へ、`std::any` から値へ。
// From a string to a number, and from a `std::any` to a value.
//
// `std::stoi` は、数として読めなければ `std::invalid_argument` を、表せる範囲を
// 越えれば `std::out_of_range` を投げる（[string.conversions]）。投げるかどうかは
// 文字列の中身で決まり、それを契約で表す手段はない。投げうることだけが分かって
// いれば、投げないと宣言した関数の中での呼び出しは捕まる。
// `std::stoi` throws `std::invalid_argument` when what it is given does not read
// as a number, and `std::out_of_range` when the value does not fit
// ([string.conversions]). Whether it throws depends on the contents of the
// string, which no contract here can state. Knowing only that it can throw is
// enough to catch a call inside a function declared not to throw.
//
// `std::any_cast` は、値を返す形と、ポインタを返す形とで違う。前者は格納して
// いる型が違えば `std::bad_any_cast` を投げ、後者は投げずに null を返す
// （[any.nonmembers]）。
// `std::any_cast` differs between the form returning a value and the one
// returning a pointer: the first throws `std::bad_any_cast` when the stored type
// differs, the second returns null instead ([any.nonmembers]).
#include <any>
#include <string>

// 投げないと宣言した関数の中で、投げうる変換を呼んでいる。
// A conversion that can throw, called inside a function declared not to throw.
int parse(const std::string& s) noexcept
{
    return std::stoi(s);
}

// 投げうることを宣言すれば、呼び出し側がそれを引き受ける。
// Declaring that it can throw hands the matter to the caller.
int parse_or_throw(const std::string& s)
{
    return std::stoi(s);
}

// 値を返す形。型が違えば投げる。
// The form returning a value: it throws when the type differs.
int take(const std::any& a) noexcept
{
    return std::any_cast<int>(a);
}

// ポインタを返す形。投げないが、null を確かめていない。
// The form returning a pointer: it does not throw, but the null is not checked.
int peek_unchecked(const std::any& a) noexcept
{
    return *std::any_cast<int>(&a);
}

// 確かめてから使っている。
// Checked before use.
int peek_checked(const std::any& a) noexcept
{
    const int* p = std::any_cast<int>(&a);
    if (p == nullptr) {
        return 0;
    }
    return *p;
}
