// `std::variant` から取り出す。
// Taking a value out of a `std::variant`.
//
// 共用体を自分で書くと、どのメンバが活性かは自分で管理することになり、取り違え
// れば未定義動作になる（[class.union]/2、この章の `variant.cpp`）。`std::variant`
// は活性な選択肢を番号で持ち、取り違えると `std::bad_variant_access` を投げる
// （[variant.get]）。未定義動作ではないが、投げないと宣言した関数の中で飛べば
// `std::terminate` が呼ばれる。
// Writing a union by hand leaves which member is active in one's own hands, and
// getting it wrong is undefined behaviour ([class.union]/2; see `variant.cpp` in
// this directory). A `std::variant` holds the active alternative as an index and
// throws `std::bad_variant_access` when the wrong one is asked for
// ([variant.get]). That is not undefined behaviour, but a throw inside a
// function declared not to throw calls `std::terminate`.
//
// 証明器は、活性な選択肢の番号を状態として持つ。`holds_alternative` が返すのは
// 「番号がこれと等しいか」であり、`get` が投げるのは「番号がこれと違うとき」
// なので、確かめてから取り出す形は投げないことが証明できる。
// The verifier holds the active alternative as part of the object's state: what
// `holds_alternative` returns is whether the index equals one, and what `get`
// throws on is the index differing from it, so checking before taking is proved
// not to throw.
#include <cstring>
#include <variant>

// 確かめずに取り出している。投げないと宣言しているので、例外が出ていく。
// Taken without checking, from a function declared not to throw.
int unchecked_get(const std::variant<int, double>& v) noexcept
{
    return std::get<int>(v);
}

// 確かめてから取り出している。
// Checked before taking.
int checked_get(const std::variant<int, double>& v) noexcept
{
    if (std::holds_alternative<int>(v)) {
        return std::get<int>(v);
    }
    return 0;
}

// 別の選択肢を確かめて、違うほうを取り出している。
// Checks one alternative and takes the other.
int wrong_check(const std::variant<int, double>& v) noexcept
{
    if (std::holds_alternative<double>(v)) {
        return std::get<int>(v);
    }
    return 0;
}

// 共用体の大きさは、要素が記憶域を共有するので最大のもの。合計で数えると
// 大きめになり、収まっていない長さを見逃す。
// A union's size is its largest member, the members sharing storage. Summing
// over-estimates and lets a length that does not fit through.
union Scalar { char c; int i; double d; };

void fill_scalar_exactly()
{
    Scalar value;
    std::memset(&value, 0, sizeof(value));
}

void fill_scalar_too_far()
{
    Scalar value;
    std::memset(&value, 0, 16);
}
