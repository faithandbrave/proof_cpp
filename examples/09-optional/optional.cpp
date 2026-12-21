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
