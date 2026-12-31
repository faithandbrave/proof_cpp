#include "geometry.h"

namespace geometry {

int clamp_to(int v, int hi) {
    if (v < 0) {
        return 0;
    }
    return v > hi ? hi : v;
}

// ラムダを返す関数を通しても、同じことが証明できる。ラムダの契約は、閉包を
// 第 1 引数に取る形で書く。
// The same is proved through a function that returns a lambda. The contract for
// a lambda takes the closure as its first argument.
static auto make_clamp(int hi) {
    return [hi](int x) { return x > hi ? hi : x; };
}

int clamp_via_lambda(int v, int hi) {
    auto f = make_clamp(hi);
    return v < 0 ? 0 : f(v);
}

}  // namespace geometry
