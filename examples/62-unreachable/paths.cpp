// 到達不能と言ったところに到達する。
// Reaching what was declared unreachable.
//
// `__builtin_unreachable()` と `std::unreachable()` は「ここには来ない」という
// 約束である。来てしまえば未定義動作で、最適化はその約束を前提に行われるので、
// 実際に何が起きるかは分からない（[expr.const] ほか）。
//
// 約束が守られているかは、そこへ至る経路が成り立つかどうかで決まる。事前条件で
// 経路を閉じておけば、約束は守られる。
//
// `__builtin_unreachable()` and `std::unreachable()` promise that control does
// not arrive. Arriving is undefined, and optimisation is done on the strength of
// that promise, so what then happens cannot be said.
//
// Whether the promise holds is whether the path to it is satisfiable. A
// precondition that closes the path keeps it.
//
//   .venv/bin/python -m cirproof examples/62-unreachable/paths.cpp --std c++17

// n ≤ 0 のときに到達する。約束が守られていない。
// Reached when n <= 0: the promise does not hold.
int unguarded(int n)
{
    if (n > 0) {
        return 1;
    }
    __builtin_unreachable();
}

// 事前条件で経路を閉じてある。約束は守られる。
// The path is closed by a precondition, so the promise holds.
int guarded(int n)
{
    if (n > 0) {
        return 1;
    }
    __builtin_unreachable();
}

// 分岐が網羅されていれば、そもそも到達しない。
// With the branches covering everything, it is not reached at all.
int covered(int n)
{
    if (n > 0) {
        return 1;
    }
    if (n <= 0) {
        return 2;
    }
    __builtin_unreachable();
}
