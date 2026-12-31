// ビットフィールド。
// Bit-fields.
//
// ビットフィールドは、記憶域の単位の一部を切り出して読み書きする。幅と位置は
// 処理系が決める（[class.bit]/1）ので、証明器は ClangIR が出した割り付けを
// そのまま使う。値域は幅から決まるので、読み出した値の範囲は証明できる。
// 幅に収まらない値を書くと切り捨てられる。これは未定義動作ではなく、2 の補数で
// の変換である（[conv.integral]/3）。切り捨てを「正しい値が入っている」と
// 思い込んだまま使うのが誤りのもとなので、そのぶんも含めて写す。
//
// A bit-field reads and writes part of a storage unit. Its width and position
// are decided by the implementation ([class.bit]/1), so the layout ClangIR
// emits is used as it stands; the range of a value read follows from the
// width. A value too wide to fit is truncated - not undefined behaviour but a
// conversion in two's complement ([conv.integral]/3) - and that truncation is
// modelled too, since the mistake it leads to is believing the value arrived
// intact.
#include <cstdint>

struct Rgb {
    unsigned r : 5;
    unsigned g : 6;
    unsigned b : 5;
};

// 読み出した値は、幅から決まる範囲に入っている。
// A value read lies in the range its width allows.
unsigned red_of(Rgb c)
{
    return c.r;
}

// 幅に収まる値を書けば、そのまま読み出せる。
// A value that fits is read back unchanged.
unsigned set_then_get(unsigned v)
{
    Rgb c{0, 0, 0};
    c.r = v;
    return c.r;
}

// 隣の欄は変わらない。記憶域の単位を共有していても、書いた欄だけが変わる。
// The neighbouring field does not change: the storage unit is shared, but only
// the field written to changes.
unsigned neighbour_kept(unsigned v)
{
    Rgb c{0, 9, 0};
    c.r = v;
    return c.g;
}

// 幅に収まらない値は切り捨てられる。32 は 5 ビットに入らないので 0 になる。
// A value too wide is truncated: 32 does not fit in five bits, so it becomes 0.
unsigned truncated()
{
    Rgb c{0, 0, 0};
    c.r = 32;
    return c.r;
}

// 符号付きのビットフィールド。4 ビットなら -8 以上 7 以下である。
// A signed bit-field: four bits hold -8 through 7.
struct Signed {
    int x : 4;
};

int signed_range(Signed s)
{
    return s.x;
}
