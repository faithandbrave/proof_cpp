// `std::bitset` の添字。
//
// 範囲外の添字は未定義動作である（[bitset.members]）。大きさは型に書いてあるので、
// `std::array<T, N>` と同じ仕組みで読める。契約からは `size this` として見える。
//
// `test(pos)` は範囲外で `out_of_range` を投げるので、未定義動作ではない。
// 投げることと未定義動作を取り違えると、正しいコードを誤りとして報告してしまう。
//
// Subscripting a `std::bitset`.
//
// An index out of range is undefined ([bitset.members]). The size is written in
// the type, so it is read the same way as for `std::array<T, N>` and shows up in
// a contract as `size this`.
//
// `test(pos)` throws `out_of_range` out of range, so it is not undefined.
// Confusing throwing with undefined behaviour would report correct code as
// wrong.
//
//   .venv/bin/python -m cirproof examples/77-bitset/index.cpp --std c++17
#include <bitset>

// 範囲に収まっている。通る。
// Inside the range, and it goes through.
bool last_bit()
{
    std::bitset<8> b;
    return b[7];
}

// 越えている。反例が出る。
// Out of range: a counterexample.
bool past_the_end()
{
    std::bitset<8> b;
    return b[100];
}

// 添字を契約で縛れば、引数で受け取っても通る。
// With the index bounded by the contract, an argument goes through too.
bool at_index(int i)
{
    std::bitset<8> b;
    return b[i];
}

// 縛っていない。反例が出る。
// Unbounded: a counterexample.
bool at_unbounded(int i)
{
    std::bitset<8> b;
    return b[i];
}

// `test` は投げるので、範囲外でも未定義動作ではない。投げないと宣言すると、
// そちらが反例になる。
// `test` throws, so out of range is not undefined. Declaring that it does not
// throw is what gets refuted.
bool tested(int i)
{
    std::bitset<8> b;
    return b.test(i);
}

// 位置を指定して立てる形は、範囲外で投げる。数を返す形もある。
// Setting by position throws out of range. There are forms that return a count
// too.
std::size_t count_after_set(int i)
{
    std::bitset<8> b;
    b.set(i);
    return b.count();
}

std::size_t count_bounded(int i)
{
    std::bitset<8> b;
    if (i < 0 || i >= 8) {
        return 0;
    }
    b.set(i);
    return b.count();
}

// `set(pos)` の範囲外は未定義動作ではなく例外である（[bitset.members]）。
// 事前条件として課すと、例外を捕まえる正しいコードまで反例になる。投げうる
// こととして書けば、投げないと宣言した関数での呼び出しだけが捕まる。
// Out of range in `set(pos)` throws rather than being undefined: as a
// precondition it would fault code that catches the exception.
void set_within(std::bitset<8>& bits)
{
    bits.set(3);
}

void set_beyond(std::bitset<8>& bits) noexcept
{
    bits.set(100);
}
