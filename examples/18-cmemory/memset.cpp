// memset の長さが領域に収まっているか。
//
// 領域のバイト数は、要素の大きさ（詰め物を含む）に個数を掛けたもの。クラス・
// 構造体の大きさを数えられないと、収まっているのに「範囲外」と報告される。
// CIR の構造体の本体は詰め物を省いているので、整列の規則で復元している。
//
// Whether memset's length fits in the region.
//
// The region's byte size is the element size, padding included, times the
// count. Without the size of a class or struct, what fits is reported as out of
// bounds. The body of a CIR struct omits padding, which is recovered with the
// alignment rules.
//
//   .venv/bin/python -m cirproof examples/18-cmemory/memset.cpp --std c++17
#include <cstring>

struct Pair { int first; int second; };

// ちょうどの長さ。通る。
// An exact length: it goes through.
void fill_pairs_exactly()
{
    Pair items[4];
    std::memset(items, 0, sizeof(items));
}

// 超える長さ。範囲外として捕まる。
// A longer one: caught as out of bounds.
void fill_pairs_too_far()
{
    Pair items[4];
    std::memset(items, 0, 100);
}

// 詰め物のある構造体。1 バイトと数えていたら、収まっているのに捕まる。
// A struct with padding: counted as one byte, what fits would be caught.
struct Tagged { char tag; int value; char flag; };

void fill_tagged_exactly()
{
    Tagged item;
    std::memset(&item, 0, sizeof(item));
}

// 宣言だけの型。この翻訳単位に定義が無いので、大きさを数えられない。記録型
// 862 個（例の延べ）のうち 121 個がこれで、ほとんどは標準ライブラリの奥にある
// 型である。分からないと報告するので安全側だが、理由は出力から読み取れる
// ようにしてある。
// A type only declared here. Its size cannot be counted without a definition in
// this translation unit. Reporting it as unknown is the safe side, and the
// reason is printed.
struct Opaque;

void wipe_opaque(Opaque* target, unsigned long length)
{
    std::memset(target, 0, length);
}
