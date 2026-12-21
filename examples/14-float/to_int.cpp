// 浮動小数点から整数への変換。
// Converting floating point to an integer.
//
// 切り捨てた値が整数型で表せなければ未定義動作である（[conv.fpint]/1）。NaN と
// 無限大も表せないので、同じく未定義動作になる。
// If the truncated value is not representable in the integer type the behaviour
// is undefined ([conv.fpint]/1). NaN and the infinities are not representable
// either, so they fall under the same rule.

// 何も確かめずに変換している。
// Converted without any check.
int unchecked(double d)
{
    return (int)d;
}

// 範囲を確かめてから変換している。
// The range is checked first.
int checked(double d)
{
    if (d != d) {
        return 0;
    }
    if (d < -2147483648.0 || d > 2147483647.0) {
        return 0;
    }
    return (int)d;
}

// 整数から浮動小数点への変換は未定義動作にならない。
// Converting an integer to floating point is never undefined.
double widen(int i)
{
    return (double)i;
}
