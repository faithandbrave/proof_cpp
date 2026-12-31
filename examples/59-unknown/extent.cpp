// 要素数が型に書いてあるかどうか。
// Whether an element count is written in the type.
//
// `std::array<T, N>` のように型に書いてあるものは、その数を使ってよい。書いて
// いないものを型の字面から拾うと、偽の証明になる。記録の中には、並びを揃える
// ための詰め物や、容量ぶんの内部配列が現れる。どちらも要素数ではない。
//
// 実際に一度壊した。型の字面に現れる `!cir.array<... x N>` を拾っていたため、
// 任意の `std::priority_queue<int>` について `size p ≡ 7` が証明できた。末尾の
// `pad !cir.array<!u8i x 7>` を読んでいたのである。内部に配列を持つ自作の構造体
// でも同じことが起きていた。そちらは容量であって、入っている数ではない。
//
// A type that writes its count, like `std::array<T, N>`, may have that number
// used. Picking a count out of the spelling of a type that does not write one is
// a false proof: a record holds padding to line things up, and an internal array
// the size of the capacity. Neither is the element count.
//
// It was broken once. Any `!cir.array<... x N>` in the spelling of the type was
// picked up, so `size p ≡ 7` was provable for any `std::priority_queue<int>`:
// the `pad !cir.array<!u8i x 7>` at the end was being read. A hand-written
// struct with an internal array had the same problem, where the number is the
// capacity and not how many are in it.
//
//   .venv/bin/python -m cirproof examples/59-unknown/extent.cpp --std c++23
#include <array>
#include <queue>

// (1) 詰め物を要素数として読んでいた。7 はアダプタの詰め物の大きさである。
// (1) The padding was read as the count; 7 is the size of the adaptor's.
int pq_size(const std::priority_queue<int>& p)
{
    return (int)p.size();
}

struct Ring {
    int data[16];
    int used;
};

// (2) 内部の配列は容量であって、入っている数ではない。
// (2) The internal array is the capacity, not how many are in it.
int ring_used(const Ring& r)
{
    return r.used;
}

// (3) 型に書いてあるものは使ってよい。こちらは通る。
// (3) What the type writes may be used, and this one goes through.
int array_bound(const std::array<int, 3>& a)
{
    return a[2];
}
