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

// オブジェクトをバイト列として覗く。その大きさだけのバイトの並びとして触れて
// よいので（[basic.types.general]/4）、`sizeof` の中なら範囲外にならない。
// Viewing an object as bytes. It may be touched as a sequence of as many bytes
// as it is wide ([basic.types.general]/4), so anything inside `sizeof` is not
// out of bounds.
unsigned char first_byte(unsigned v)
{
    return *reinterpret_cast<unsigned char*>(&v);
}

// 先頭以外のバイト。添字はバイトを数えているので、要素の幅で割ればどの要素の
// 何バイト目かが決まる。リトルエンディアンなら 2 バイト目は 8〜15 ビット目である。
// A byte other than the first. The subscript counts bytes, so dividing by the
// width of an element settles which byte of which element it is. On a
// little-endian target the second byte is bits 8 to 15.
unsigned char second_byte(unsigned v)
{
    return reinterpret_cast<unsigned char*>(&v)[1];
}

// 添字が記号のまま。どの要素かは記憶域の添字として、どのビットかは桁送りの量と
// して、式のまま残せる。添字を場合分けしなくても、値についての契約が書ける。
// A subscript that stays symbolic. Which element it is can be left as the
// subscript into storage and which bits as the amount to shift by, so a
// contract about the value can be written without splitting on the subscript.
unsigned char byte_at(unsigned v, int k)
{
    return reinterpret_cast<unsigned char*>(&v)[k];
}

// 大きさを越えたバイト。これは範囲外である。
// A byte past the width: this is out of bounds.
unsigned char past_the_end(unsigned v)
{
    return reinterpret_cast<unsigned char*>(&v)[4];
}

// 配置の境界。
// Alignment.
//
// `char*` に読み替えてから進めると、要素の境界に乗っていない位置を指せる。その
// 位置を元の型として読むと未定義動作になる（[basic.align]/1）。1 バイトとして
// 読むぶんにはどの位置でもよい。
// Reinterpreted as `char*` and advanced, a pointer can land off the element
// boundary. Reading there as the original type is undefined ([basic.align]/1);
// reading a byte at a time is fine anywhere.
int shifted_by_one(int* a) noexcept
{
    char* bytes = reinterpret_cast<char*>(a);
    return *reinterpret_cast<int*>(bytes + 1);
}

// 大きさの分かる列で試す。ポインタで受け取ると、4 バイト進めた先が領域に収まる
// ことを言えない。添字の単位がバイトになる一方、上限は要素数で数えるので、収まる
// かどうかを言うには過度に大きな数が要る。安全側に外れるだけだが、この例では境目
// のほうを見たいので、大きさの分かる列にしてある。
// Tried on a sequence whose size is known. Taken as a pointer, that four bytes
// on fits cannot be said: the subscript counts bytes while the bound counts
// elements, so saying it fits would take an unreasonably large number. That errs
// on the safe side, but this example is about the boundary, so the sequence has
// a known size.
int shifted_by_four() noexcept
{
    int a[2] = {1, 2};
    char* bytes = reinterpret_cast<char*>(a);
    return *reinterpret_cast<int*>(bytes + 4);
}

// 刻みと要素の大きさが食い違うときの範囲。`char*` に読み替えてから進めると添字は
// バイトで数えるので、要素数のままの上限と比べると、正しいコードに「範囲外」と
// 出る。両方をバイトで数え直すようにした。緩めたわけではなく、8 バイト先
// （3 つめの要素にあたる位置）は引き続き反例になる。
// The range when the stride and the element size differ. Reinterpreted as
// `char*` and advanced, the subscript counts bytes, so comparing it against a
// bound still counted in elements reports correct code as out of range. Both are
// now counted in bytes. Nothing was loosened: eight bytes on, where the third
// element would be, is still refuted.
int eight_bytes_on() noexcept
{
    int a[2] = {1, 2};
    char* bytes = reinterpret_cast<char*>(a);
    return *reinterpret_cast<int*>(bytes + 8);
}

char last_byte() noexcept
{
    int a[2] = {1, 2};
    char* bytes = reinterpret_cast<char*>(a);
    return bytes[7];
}

char one_byte_past() noexcept
{
    int a[2] = {1, 2};
    char* bytes = reinterpret_cast<char*>(a);
    return bytes[8];
}
