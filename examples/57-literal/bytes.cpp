// 文字列リテラルの中身。
// The contents of a string literal.
//
// ClangIR では、リテラルは `#cir.const_array<"abc" : !cir.array<!s8i x 3>,
// trailing_zeros>` という形の定数として現れる。中身をそのまま記憶域に入れて
// おくと、各バイトの値と NUL 終端の位置について言えるようになる。
// In ClangIR a literal appears as a constant of the form
// `#cir.const_array<"abc" : !cir.array<!s8i x 3>, trailing_zeros>`. Putting the
// contents into the storage lets the value of each byte, and where the NUL
// terminator sits, be stated.
//
//   .venv/bin/python -m cirproof examples/57-literal/bytes.cpp --std c++23

char first_byte() noexcept
{
    const char* s = "abc";
    return s[0];
}

// `trailing_zeros` は残りが 0 で埋まることを表す。終端はここにある。
// `trailing_zeros` says the rest is filled with zeros; that is where the
// terminator sits.
char terminator() noexcept
{
    const char* s = "abc";
    return s[3];
}

// 数の配列も同じ扱いになる。
// An array of numbers is handled the same way.
int second_number() noexcept
{
    static const int table[] = {10, 20, 30};
    return table[1];
}

// 終端の位置が分かるので、`strlen` の値も分かる。書き換えたあとは分からなく
// なる（終端を消したかどうかを追うより、捨てて「分からない」に倒す）。
// Since where the terminator sits is known, so is the value of `strlen`. After a
// write it is not: rather than track whether the terminator was overwritten, it
// is dropped and left unknown.
#include <cstring>
#include <cstddef>

std::size_t length_of_literal() noexcept
{
    char buf[8] = "abc";
    return std::strlen(buf);
}

std::size_t length_after_write() noexcept
{
    char buf[8] = "abc";
    buf[3] = 'd';
    return std::strlen(buf);
}

// 終端の位置が分かれば、`strcpy` が収まるかどうかも言える。収まらない形は
// 桁あふれとして捕まる（ISO C 7.26.2.3）。写したあとは、写した先の長さも分かる。
// With the terminator's position known, whether a `strcpy` fits can be stated;
// one that does not is caught as an overflow. After the copy the length of the
// destination is known too.
void copy_fits() noexcept
{
    char dst[8] = {};
    const char* src = "abc";
    std::strcpy(dst, src);
}

void copy_overflows() noexcept
{
    char dst[2] = {};
    const char* src = "abc";
    std::strcpy(dst, src);
}

std::size_t length_after_copy() noexcept
{
    char dst[8] = {};
    const char* src = "abc";
    std::strcpy(dst, src);
    return std::strlen(dst);
}
