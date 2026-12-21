// 呼び出すだけの側。本体はここに無いが、ヘッダの契約が義務と仮定になる。
// The calling side. The bodies are elsewhere, but the header's contract
// becomes the obligations and the assumptions here.
#include "shape.hpp"

// 事前条件を満たしている。事後条件から 0 以上だと分かるので、割る数が 0 に
// なることも無い。
// The precondition holds, and the postcondition says the result is at least 0,
// so the divisor is never 0.
int scaled(int value)
{
    return 100 / (shape::clamp_to(value, 5) + 1);
}

// 上限に負の数を渡している。呼び出し先の事前条件 `0 ≤ arg1` を満たさない。
// Hands a negative bound, which breaks the callee's precondition `0 ≤ arg1`.
int bad_bound(int value)
{
    return shape::clamp_to(value, -1);
}

// 幅が上限を越えうる。呼び出し先は 10000 までしか受けない。
// The width may exceed the bound; the callee accepts only up to 10000.
int unbounded_area(int w)
{
    return shape::area(w, 10);
}
