// 空でないこと・null でないこと・0 でないことを型に持つ。
// Carrying non-emptiness, non-nullness and non-zeroness in the type.
//
// どれも「使うところで確かめる」代わりに「作るところで一度確かめる」形である。
// 確かめた事実が型に乗るので、受け取る側は検査を書かなくてよく、それでも
// 未定義動作が起きないことが証明できる。
//
// Each of these checks once where the value is built instead of at every use.
// The fact rides along in the type, so whoever receives one writes no check and
// freedom from undefined behaviour is still proved.
#include "proof/dependent.hpp"

// 空でない列。先頭も末尾も、事前条件なしで取れる。
// A non-empty sequence: the first and the last element come out with no
// precondition.
int first_and_last(int* p, unsigned long n)
{
    if (n == 0) {
        return 0;
    }
    proof::non_empty<int> xs(p, n);
    return xs.front() + xs.back();
}

// 長さを確かめずに空でない列を作ると、構築の事前条件で止まる。
// Building a non-empty sequence without checking the length is stopped by the
// precondition of construction.
int unchecked_front(int* p, unsigned long n)
{
    proof::non_empty<int> xs(p, n);
    return xs.front();
}

// null でないポインタ。参照を外すところでは確かめない。
// A pointer that is not null: dereferencing it checks nothing.
int through(int* p)
{
    if (p == nullptr) {
        return 0;
    }
    proof::not_null<int> q(p);
    return q.deref();
}

// 0 でない除数。割るところでは確かめない。
// A divisor that is not zero: the division checks nothing.
int divide(int a, int d)
{
    if (d == 0) {
        return 0;
    }
    proof::nonzero<int> nz(d);
    return a / nz.get();
}
