// 列の一部を切り出す。
// Taking a part of a sequence.
//
// `substr` と `subspan` は、どちらも範囲を越えたときの扱いが違う。`std::string` と
// `std::string_view` の `substr` は pos > size() で `std::out_of_range` を投げ、
// `std::span` の `subspan` / `first` / `last` は投げずに未定義動作になる
// （[string.view.ops]、[span.sub]）。
// `substr` and `subspan` differ in what happens past the end: `substr` on a
// `std::string` or `std::string_view` throws `std::out_of_range` when
// pos > size(), while `subspan`, `first` and `last` on a `std::span` do not
// throw -- they are undefined behaviour ([string.view.ops], [span.sub]).
//
// 切り出した結果は、元の列と同じ中身を指す別の view である。元の view が書き
// 換わっても無効にはならないので、取り出した参照とは別の扱いになる。
// What comes back is another view onto the same contents, not a reference into
// the view object, so it is not invalidated when the original view changes.
#include <span>
#include <string_view>

// 範囲を確かめずに切り出している。投げないと宣言しているので、例外が出ていく。
// Sliced without checking the range. The function is declared not to throw, so
// the exception leaves it.
std::string_view unchecked_tail(std::string_view s, std::size_t n) noexcept
{
    return s.substr(n);
}

// 確かめてから切り出している。
// Checked first.
std::string_view checked_tail(std::string_view s, std::size_t n) noexcept
{
    if (n > s.size()) {
        return {};
    }
    return s.substr(n);
}

// span の切り出しは例外ではなく未定義動作なので、事前条件として問われる。
// Slicing a span is undefined behaviour rather than an exception, so it is
// asked as a precondition.
std::span<const int> unchecked_part(std::span<const int> s, std::size_t n)
{
    return s.subspan(n);
}

std::span<const int> checked_part(std::span<const int> s, std::size_t n)
{
    if (n > s.size()) {
        return {};
    }
    return s.subspan(n);
}

// 先頭から n 個。これも範囲に収まっていることが事前条件である。
// The first n: staying inside the range is a precondition here too.
std::span<const int> head(std::span<const int> s, std::size_t n)
{
    if (n > s.size()) {
        return {};
    }
    return s.first(n);
}
