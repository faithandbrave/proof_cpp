// 値に依存する型のライブラリが、proof_cpp なしで素のコンパイラだけで通ること。
// That the library of value-dependent types compiles with a plain compiler, with
// no proof_cpp in sight.
#include "proof/dependent.hpp"

#include <cassert>

int main()
{
    proof::ranged<int, 0, 100> percent(40);
    percent.add(10);
    assert(percent.get() == 50);

    proof::vec<int, 3> v;
    v.put(proof::fin<3>(1), 7);
    assert(v.at(proof::fin<3>(1)) == 7);

    int data[3] = {1, 2, 3};
    proof::sized<int> region(data, 3);
    assert(region.at(0) == 1);

    proof::non_empty<int> head(data, 3);
    assert(head.front() == 1);
    assert(head.back() == 3);

    proof::not_null<int> p(data);
    assert(p.deref() == 1);

    proof::nonzero<int> d(4);
    assert(100 / d.get() == 25);
    return 0;
}
