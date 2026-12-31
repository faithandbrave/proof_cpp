// 長さ接頭つきのバイト列を読む。
// Reading a length-prefixed byte record.
//
// 実務で境界の誤りがいちばん出るのが、この形である。「長さを読んでから、その
// ぶんだけ進む」という手順は、長さが残りを越えていないかを毎回確かめなければ
// ならない。確かめ忘れると領域の外を読む。
// This shape is where boundary errors turn up most in practice. "Read a length,
// then advance that far" requires checking every time that the length does not
// exceed what is left; forgetting the check reads past the region.
//
//   .venv/bin/python -m cirproof examples/58-parser/record.cpp --std c++17
#include <cstddef>

// 残りの長さを確かめてから読む。
// The remaining length is checked before reading.
int read_field(const unsigned char* buf, std::size_t size, std::size_t at) noexcept
{
    if (at >= size) {
        return -1;
    }
    std::size_t len = buf[at];
    if (len > size - at - 1) {
        return -1;              // 残りを越えている
    }
    int total = 0;
    for (std::size_t i = 0; i < len; ++i) {
        total += buf[at + 1 + i];
    }
    return total;
}

// 残りを確かめていない。長さが残りを越えると領域の外を読む。
// The remaining length is not checked: a length past the end reads outside.
int read_field_unchecked(const unsigned char* buf, std::size_t size,
                         std::size_t at) noexcept
{
    if (at >= size) {
        return -1;
    }
    std::size_t len = buf[at];
    int total = 0;
    for (std::size_t i = 0; i < len; ++i) {
        total += buf[at + 1 + i];
    }
    return total;
}

// 十進数を読む。桁を足していく形は、確かめないと必ず桁あふれする。
// Reading a decimal number. Accumulating digits overflows unless it is checked.
//
// `total * 10 + d` を書く前に「その計算が int に収まるか」を確かめる。上限と
// 比べる形にしておけば、計算そのものは桁あふれしない。
// Before writing `total * 10 + d`, check that the result fits in an int.
// Comparing against the limit first keeps the computation itself from
// overflowing.
int parse_decimal(const unsigned char* buf, std::size_t size) noexcept
{
    int total = 0;
    for (std::size_t i = 0; i < size; ++i) {
        unsigned char c = buf[i];
        if (c < '0' || c > '9') {
            return -1;
        }
        int d = static_cast<int>(c) - '0';
        if (total > (2147483647 - d) / 10) {
            return -1;          // 掛けると越える
        }
        total = total * 10 + d;
    }
    return total;
}

// 確かめていない。桁あふれする。
// Unchecked: it overflows.
int parse_decimal_unchecked(const unsigned char* buf, std::size_t size) noexcept
{
    int total = 0;
    for (std::size_t i = 0; i < size; ++i) {
        unsigned char c = buf[i];
        if (c < '0' || c > '9') {
            return -1;
        }
        total = total * 10 + (static_cast<int>(c) - '0');
    }
    return total;
}
