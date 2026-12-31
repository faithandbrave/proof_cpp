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
