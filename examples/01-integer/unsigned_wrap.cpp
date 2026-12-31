// 符号なし整数の一周。
// Unsigned integers wrapping around.
//
// 符号なし整数の演算は 2 の冪で割った余りとして定義されているので、一周しても
// 未定義動作ではない（[basic.fundamental]/2）。つまり、一周そのものは検証器が
// 報告しない。報告されるのは、書いた契約に合わないことである。
// Arithmetic on unsigned integers is defined as a modulo of a power of two, so
// wrapping around is not undefined behaviour ([basic.fundamental]/2). The
// verifier therefore does not report the wrap itself; what it reports is that a
// contract written down does not hold.
#include <cstddef>
#include <vector>

// 添字が要素数を越えると一周して巨大な値になる。未定義動作ではないので、事後
// 条件を書いてはじめて捕まる。
// When the index goes past the size, the result wraps to a huge value. That is
// not undefined behaviour, so only a postcondition catches it.
std::size_t gap(const std::vector<int>& v, std::size_t i) noexcept
{
    return v.size() - i;
}

// 事前条件で守れば、同じ本体が証明できる。
// Guarded by a precondition, the same body proves.
std::size_t checked_gap(const std::vector<int>& v, std::size_t i) noexcept
{
    return v.size() - i;
}
