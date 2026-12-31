// 列挙の値の範囲。
// The range of values of an enumeration.
//
// 下敷きの型を指定しない列挙には、列挙子から決まる値の範囲がある
// （[dcl.enum]/8）。すべての列挙子を表せる最小のビットフィールドの範囲である。
// その外にある値をその列挙へ変換すると、動作は未定義になる
// （[expr.static.cast]/10）。
// An unscoped enumeration with no fixed underlying type has a range of values
// fixed by its enumerators ([dcl.enum]/8): that of the smallest bit-field able
// to hold them all. Converting a value outside that range to the enumeration
// has undefined behaviour ([expr.static.cast]/10).
//
// この範囲は ClangIR に残っていない。列挙はすでに下敷きの型へ落ちていて、
// `static_cast<Small>(i)` は `cir.cast integral` としか現れない。そこで検証器は
// 同じコンパイラをもう一度 `-fsyntax-only` で走らせ、抽象構文木から範囲を拾って
// 位置で突き合わせる（`cirproof/astinfo.py`）。
// The range is not in ClangIR: the enumeration has already been lowered to its
// underlying type, and `static_cast<Small>(i)` appears as no more than a
// `cir.cast integral`. So the verifier runs the same compiler again with
// `-fsyntax-only`, takes the range from the abstract syntax tree and matches it
// by source position (`cirproof/astinfo.py`).

// 列挙子は 0, 1, 2 なので、範囲は 0..3 になる（2 ビットで足りる）。
// The enumerators are 0, 1 and 2, so the range is 0..3 (two bits suffice).
enum Small { red = 0, green = 1, blue = 2 };

// 任意の整数を入れている。範囲の外かもしれない。
// Any integer at all goes in. It may be outside the range.
Small unchecked(int i) noexcept
{
    return static_cast<Small>(i);
}

// 範囲を確かめてから入れている。
// Checked against the range before going in.
Small checked(int i) noexcept
{
    if (i < 0 || i > 3) {
        return red;
    }
    return static_cast<Small>(i);
}

// 列挙子が 0..4 なら、3 ビット要るので範囲は 0..7 に広がる。4 を越える値だけが
// 範囲の外になる。
// With enumerators 0..4 three bits are needed, so the range widens to 0..7.
// Only a value past 4 falls outside it.
enum Wider { w0, w1, w2, w3, w4 };

Wider within_seven(int i) noexcept
{
    if (i < 0 || i > 7) {
        return w0;
    }
    return static_cast<Wider>(i);
}

// 列挙から整数へ出す向きは未定義動作ではない。範囲の外の値を持っていても、
// 下敷きの型として読むだけだからである。
// Coming out of the enumeration into an integer is not undefined: even holding a
// value outside the range, it is only read as the underlying type.
int as_number(Small c) noexcept
{
    return static_cast<int>(c);
}
