// 構造体のポインタを歩いたときの範囲。
//
// メンバは別の記憶域として扱うので、メンバを取り出すところで範囲を見ないと、
// 範囲外の位置が先頭 0 の記憶域に化けて、以後どこでも捕まらない。
// `S* p = a; (p + 4)->a` が通っていた。
//
// 歩幅は構造体の実寸（詰め物を含む）である。1 バイトと数えると、4 つ進んでも
// 4 バイトしか進まず、32 バイトの領域に収まって見える。
//
// The range when walking a pointer to a struct.
//
// Members are separate storage, so without checking the range where a member is
// taken, an out-of-range position turns into storage at offset zero and is
// caught nowhere after: `S* p = a; (p + 4)->a` went through.
//
// The stride is the struct's real size, padding included. Counted as one byte,
// advancing by four advances only four bytes and looks inside a thirty-two byte
// region.
//
//   .venv/bin/python -m cirproof examples/04-pointer/struct_stride.cpp --std c++17
struct Pair { int first; int second; };

// 範囲内。通る。
// In range: it goes through.
int within_range()
{
    Pair items[4];
    Pair* p = items;
    p[3].first = 7;
    return (p + 3)->first;
}

// 末尾の次。捕まる。
// One past the end: caught.
int past_the_end()
{
    Pair items[4];
    Pair* p = items;
    p[3].first = 1;
    return (p + 4)->first;
}

// 添字で書いても同じ。
// The same written with a subscript.
int past_the_end_by_subscript()
{
    Pair items[4];
    Pair* p = items;
    p[3].first = 1;
    return p[4].first;
}

// 構造体まるごとの複写。参照外しと同じく、読む側も範囲に入っていること。
// `cir.copy` は両端を見ていなかったので、これが通っていた。
// Copying a whole struct: the side read from must be in range as well. Both
// ends of a `cir.copy` went unchecked, so this went through.
int copy_past_the_end()
{
    Pair items[4];
    Pair* p = items;
    p[3].first = 1;
    Pair value = *(p + 4);
    return value.first;
}

// 範囲内の複写。通る。
// A copy in range: it goes through.
int copy_within_range()
{
    Pair items[4];
    Pair* p = items;
    p[3].first = 7;
    Pair value = *(p + 3);
    return value.first;
}
