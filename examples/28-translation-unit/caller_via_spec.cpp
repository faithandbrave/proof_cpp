// 契約ファイルを `-s` で渡して検証する側。
// The side verified by passing the contract file with `-s`.
#include "shape.hpp"

namespace shape {
// 本体はほかの翻訳単位にある。
// The body lives in another translation unit.
int scale(int value, int factor);
}  // namespace shape

// 事前条件を満たし、事後条件から割る数が 0 にならず、桁あふれもしないと分かる。
// The precondition holds, and the postcondition rules out both a zero divisor
// and an overflow.
int scaled_up(int value)
{
    if (value < 0 || value > 1000) {
        return 0;
    }
    return 1000 / (shape::scale(value, 10) + 1);
}

// 倍率に 0 を渡している。呼び出し先の事前条件 `0 < factor` を満たさない。
// Hands a zero factor, which breaks the callee's precondition `0 < factor`.
int zero_factor(int value)
{
    if (value < 0 || value > 1000) {
        return 0;
    }
    return shape::scale(value, 0);
}
