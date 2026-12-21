// 契約を書かずに、未定義動作の検査だけを行う例。
// Examples checked for undefined behaviour alone, with no contracts.
//
//   ./verify examples/01-integer/undefined_behavior.cpp --all

int read_uninitialized()
{
    int x;
    return x;
}

int out_of_range(int i)
{
    int a[4];
    a[0] = 0;
    a[1] = 1;
    a[2] = 2;
    a[3] = 3;
    return a[i];
}

int multiply(int a, int b)
{
    return a * b;
}

int modulo(int a, int b)
{
    return a % b;
}

// 符号なし整数の桁あふれは定義された動作なので、検証条件は出ない。
// Unsigned wraparound is defined behaviour, so no condition is generated.
unsigned wrapping_add(unsigned a, unsigned b)
{
    return a + b;
}
