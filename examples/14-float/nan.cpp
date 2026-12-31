// 浮動小数点数が NaN や無限大にならないこと。
// Keeping floating point results away from NaN and infinity.
//
// NaN は未定義動作ではなく、IEEE 754 が定めた値である。それでも意図しない NaN は
// 誤りであることが多いので、契約で「NaN にならない」ことを要求できる。
// NaN is not undefined behaviour; it is a value IEEE 754 prescribes. An
// unintended NaN is usually a mistake all the same, so a contract can require
// that the result is not one.

// 0 / 0 は NaN になる。
// Zero divided by zero gives NaN.
double divide(double a, double b)
{
    return a / b;
}

// 入力が NaN でなく、除数が 0 でなければ、商も NaN にならない。
// With neither input a NaN and a nonzero divisor, the quotient is not a NaN.
double divide_guarded(double a, double b)
{
    return a / b;
}

// 無限大どうしの引き算は NaN になる。
// Subtracting one infinity from another gives NaN.
double difference(double a, double b)
{
    return a - b;
}

// 入力が有限なら、積が NaN になることはない（無限大にはなりうる）。
// With finite inputs the product is never a NaN, though it may be infinite.
double product(double a, double b)
{
    return a * b;
}

// 自分自身と等しくないかどうかで NaN を判定する。
// Comparing a value with itself is the test for NaN.
bool is_nan(double x)
{
    return x != x;
}

// long double も同じように扱う。ClangIR は表現に使う型を中に持つので
// (`!cir.long_double<!cir.double>`)、幅はそこから取る。この環境では double と
// 同じ 64 ビットだが、C++ では別の型なので、型を読み替えたアクセスの判定では
// 同じものと見なさない。
// A long double is handled the same way. ClangIR carries the type used for its
// representation inside it (`!cir.long_double<!cir.double>`), and the width is
// taken from there. Here it is the same 64 bits as a double, but in C++ it is a
// distinct type, and access through one as the other is not treated as the same.
long double extended_sum(long double a, long double b)
{
    return a + b;
}
