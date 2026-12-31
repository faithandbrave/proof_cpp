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
