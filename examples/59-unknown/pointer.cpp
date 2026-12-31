// 持っているかどうかを、断じすぎていないか。
// Not asserting too much about whether something is held.
//
// 「持っている」と立てる契約は、立てた瞬間から参照外しを許してしまう。立てて
// よいのは本当に持っているときだけである。`std::unique_ptr` を null から
// 構築する形は、立ててはいけない側になる。
//
// A contract that raises "holds something" permits a dereference from that
// moment on, so it may be raised only where something really is held.
// Constructing a `std::unique_ptr` from a null pointer is on the other side.
//
//   .venv/bin/python -m cirproof examples/59-unknown/pointer.cpp --std c++23
#include <memory>
#include <optional>

// null から構築したものは、参照外しできない。
// Constructed from null, it cannot be dereferenced.
int from_null()
{
    std::unique_ptr<int> p(nullptr);
    return *p;
}

// 受け取った optional が値を持つとは限らない。
// An optional received need not hold a value.
int unchecked_optional(const std::optional<int>& o)
{
    return *o;
}
