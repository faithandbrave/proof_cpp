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
