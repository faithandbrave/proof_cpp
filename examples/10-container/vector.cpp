// 連続した列の添字アクセス。
// Subscripting a contiguous sequence.
//
// std::vector::operator[] は範囲外のとき未定義動作である。検証器は size() の
// 戻り値を要素数として覚え、添字がその範囲に収まることを事前条件として課す。
// std::vector::operator[] is undefined behaviour out of range. The verifier
// remembers what size() returned as the element count, and requires the
// subscript to fall within it.
//
// at() には事前条件を課さない。範囲外で例外を投げるのは規格が定めた動作である。
// at() carries no precondition: throwing out of range is what the standard
// prescribes.
#include <vector>
#include <cstddef>

// 添字を確かめずに読んでいる。
// Reads without checking the subscript.
int unchecked(std::vector<int>& v, std::size_t i)
{
    return v[i];
}

// size() と比べてから読んでいる。
// Compares against size() first.
int checked(std::vector<int>& v, std::size_t i)
{
    if (i < v.size()) {
        return v[i];
    }
    return 0;
}

// 空かどうかを確かめずに先頭を読んでいる。
// Reads the first element without checking whether the sequence is empty.
int first_unchecked(std::vector<int>& v)
{
    return v[0];
}

// 境界をひとつ間違えている。
// Off by one at the boundary.
int off_by_one(std::vector<int>& v, std::size_t i)
{
    if (i <= v.size()) {
        return v[i];
    }
    return 0;
}

// 空でないことを確かめてから先頭を見る。empty() の戻り値は要素数に結びつけて
// あるので、この形が証明できる。
// Checks that the sequence is not empty before looking at the front. The result
// of empty() is tied to the element count, so this form is proved.
int front_if_nonempty(std::vector<int>& v)
{
    if (!v.empty()) {
        return v.front();
    }
    return 0;
}

// 確かめずに先頭を見ている。
// Looks at the front without checking.
int front_unchecked(std::vector<int>& v)
{
    return v.front();
}

// resize は要素数をそのまま置き換える（[vector.capacity]）。そのあとの添字が
// 範囲内であることは、要素数から証明できる。
// `resize` sets the element count as given ([vector.capacity]), and a subscript
// after it is proved in range from that count.
int after_resize(std::vector<int>& v)
{
    v.resize(4);
    return v[3];
}

// 置き換えた要素数を越えた添字。
// A subscript past the count it was resized to.
int past_resize(std::vector<int>& v)
{
    v.resize(4);
    return v[4];
}

// 空の列では `begin()` が終端と同じものを返すので、参照外しは未定義動作になる。
// `empty()` で守れば通る。`push_back` のあとは空でないので、取り直したイテレータ
// はそのまま参照外しできる。
// On an empty sequence `begin()` returns the same thing as the end, so
// dereferencing it is undefined; guarding with `empty()` proves it. After a
// `push_back` the sequence is not empty, so an iterator taken again can be
// dereferenced as it is.
int first_unguarded(const std::vector<int>& v) noexcept
{
    return *v.begin();
}

int first_guarded(const std::vector<int>& v) noexcept
{
    if (v.empty()) {
        return 0;
    }
    return *v.begin();
}

int first_after_push(std::vector<int>& v) noexcept
{
    v.push_back(1);
    return *v.begin();
}

// capacity は確保済みの大きさを返す。要素数以上であることが規格で定まっている
// （[vector.capacity]）。
// `capacity` returns how much is allocated, and the standard fixes it to be at
// least the number of elements.
std::size_t room(const std::vector<int>& v) noexcept
{
    return v.capacity();
}

// 代入すると、要素数は相手と同じになる（[container.reqmts]）。結んでおかないと
// 別々の未知になり、代入したのに要素数が違う、という反例が出てしまう。
// An assignment makes the size the same as the other's. Without tying them they
// would be two independent unknowns, and a counterexample would show an
// assignment leaving the sizes different.
void copy_vector(std::vector<int>& dst, const std::vector<int>& src) noexcept
{
    dst = src;
}

// assign は要素数を、渡した個数にする（[sequence.reqmts]）。
// `assign` makes the size the number handed in.
void assign_n(std::vector<int>& v, std::size_t n) noexcept
{
    v.assign(n, 0);
}

// 局所の列を作っても、呼び出し側が引数について知っていたことは消えない。
// 破棄は自分の持ち物を手放すだけで、ほかのオブジェクトには触れないからである。
// 破棄に契約が無いと「何をするか分からない関数」として扱われ、局所の列を 1 つ
// 作っただけで引数の要素数すら分からなくなっていた。
// Making a local sequence does not wipe what the caller knew about its
// arguments: destruction only lets go of what that object held. Without a
// contract on destruction it counted as a call that might do anything, and one
// local sequence was enough to lose even the argument's size.
std::size_t copy_constructed(const std::vector<int>& src) noexcept
{
    std::vector<int> dst(src);
    return dst.size();
}
