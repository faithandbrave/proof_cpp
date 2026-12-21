// 契約を書かずに、未定義動作の検査だけを行う例。
// 検証: ./verify examples/undefined_behavior.cpp --all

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

unsigned wrapping_add(unsigned a, unsigned b)
{
    return a + b;
}
