// 型を読み替えたアクセス。
// Access through a type the object does not have.
//
// オブジェクトを、その動的な型と関係のない型で読み書きすると未定義動作になる
// （[basic.lval]/11）。最適化がこの規則を前提にするので、動いているように見えて
// 最適化で壊れる、という形で表に出る。
// Reading or writing an object through a type unrelated to its dynamic type is
// undefined behaviour ([basic.lval]/11). Optimisations assume this rule, so the
// usual way it surfaces is code that appears to work and breaks when optimised.
//
// 許されるのは、オブジェクトの型そのもの、符号だけ違う同じ型、そして
// `char` / `unsigned char` / `std::byte` としてのアクセスである。
// What is allowed is the type of the object itself, the same type differing only
// in signedness, and access as `char`, `unsigned char` or `std::byte`.
#include <cstring>

// float のオブジェクトへ int として書き込んでいる。
// An int is written into an object that is a float.
int punned_write(float f)
{
    int* p = reinterpret_cast<int*>(&f);
    *p = 1;
    return *p;
}

// float のオブジェクトを int として読んでいる。
// An object that is a float is read as an int.
int read_as_int(float f)
{
    return *reinterpret_cast<int*>(&f);
}

// 符号だけ違う型としてのアクセス。許される（[basic.lval]/11.2）。
// Access through the same type differing only in signedness: allowed
// ([basic.lval]/11.2).
int as_signed(unsigned u)
{
    return *reinterpret_cast<int*>(&u);
}

// memcpy でビット列を写す。これが正しい書き方である。
// Copying the bits with memcpy: this is the way to write it.
int by_memcpy(float f)
{
    int out;
    std::memcpy(&out, &f, sizeof(out));
    return out;
}
