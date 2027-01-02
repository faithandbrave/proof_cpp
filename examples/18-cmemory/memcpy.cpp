// memcpy はコピー元とコピー先が重なると未定義動作。重なってよいのは memmove だけ。
// memcpy leaves overlapping regions undefined; only memmove allows them.
//
// ISO C 7.26.2.1 (memcpy): "If copying takes place between objects that overlap,
// the behavior is undefined." 7.26.2.2 (memmove) にはこの制限がない。
// 7.26.2.2 places no such restriction on memmove.
//
//   .venv/bin/python -m cirproof examples/18-cmemory/memcpy.cpp --all

#include <cstring>

// 重ならないことを呼び出し側の義務にする。証明できる。
// Non-overlap is the caller's obligation here, and this is proved.
void copy_apart(int* dst, const int* src, int n) {
    std::memcpy(dst, src, n * sizeof(int));
}

// 同じ配列の中で 1 要素ずらしてコピーしている。領域が重なるので未定義動作。
// Copying one element along inside the same array: the regions overlap.
void shift_left_broken(int* a, int n) {
    std::memcpy(a, a + 1, (n - 1) * sizeof(int));
}

// memmove なら重なっていてよい。
// memmove allows the overlap.
void shift_left_ok(int* a, int n) {
    std::memmove(a, a + 1, (n - 1) * sizeof(int));
}

// 同じ配列でも、範囲が離れていれば重ならない。
// Within one array, regions far enough apart do not overlap.
void copy_halves(int* a) {
    std::memcpy(a, a + 8, 4 * sizeof(int));
}

// C の文字列関数のうち、長さを渡さないものは NUL 終端までの長さに結果が左右
// される。終端の位置を表す仕組みがないので、`strcpy` / `strcat` / `strlen` は
// 打ち切る。長さを渡す `strncpy` は memcpy と同じように扱える。
// Among the C string functions, those taking no length depend on how far the
// NUL terminator is. There is no way to express where it sits, so `strcpy`,
// `strcat` and `strlen` are refused. `strncpy`, which takes a length, is handled
// like memcpy.
#include <cstring>

void copy_n(char* dst, const char* src, std::size_t n) noexcept
{
    std::strncpy(dst, src, n);
}

// 読むだけの関数は、終端を知らなくても扱える。null を渡すのが未定義動作である
// ことは言える。
// A function that only reads is handled without knowing the terminator: that
// passing null is undefined can still be said.
int compare(const char* a, const char* b) noexcept
{
    return std::strcmp(a, b);
}

// 探す側は、見つからなければ null を返す。確かめずに参照外しすれば捕まる。
// A search returns null when it finds nothing; dereferencing it unchecked is
// caught.
char first_found(const char* s, int c) noexcept
{
    const char* p = std::strchr(s, c);
    return *p;
}

// 読むだけの関数でも、長さが領域を越えれば範囲外の読み出しになる。書く側は
// 組み込みの扱いで捕まえているが、読むだけの関数には枠が無いので、契約の
// 事前条件として書いてある。
// A function that only reads also reads out of range when the length exceeds
// the region. The writing side is caught by built-in handling; a reading
// function has no frame, so the contract asks for it as a precondition.
int compare_too_far() noexcept
{
    char a[4] = {1, 2, 3, 4};
    char b[4] = {1, 2, 3, 4};
    return std::memcmp(a, b, 1000);
}

int compare_fits() noexcept
{
    char a[4] = {1, 2, 3, 4};
    char b[4] = {1, 2, 3, 4};
    return std::memcmp(a, b, 4);
}

// 構造体まるごとの複写。型のバイト数を数えられないと、収まっているのに
// 「範囲外」と報告される。CIR の構造体の本体は詰め物を省いているので、
// 整列の規則で復元している。
// Copying a whole struct. Without the type's byte size, what fits is reported
// as out of bounds. The body of a CIR struct omits padding, which is recovered
// with the alignment rules.
struct Record { char tag; int value; char flag; };

int copy_whole_record(const Record* src)
{
    Record dst;
    std::memcpy(&dst, src, sizeof(Record));
    return dst.value;
}

// `bytes_of p` は領域のバイト数を読むだけで、事前条件に書いても領域の大きさは
// 決まらない。決めるのは `size p` のほうである。バイト数の話だからと
// `bytes_of` を書くと、長さが収まるかどうかを確かめられないまま残る。
// `bytes_of p` only reads a region's byte size: writing it in a precondition
// does not establish how large the region is, which `size p` does.
void copy_bounded_by_bytes_of(char* into, const char* from, unsigned long n)
{
    std::memcpy(into, from, n);
}

void copy_bounded_by_size(char* into, const char* from, unsigned long n)
{
    std::memcpy(into, from, n);
}
