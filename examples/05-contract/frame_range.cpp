// 書き換える範囲を限って宣言する。
// Declaring the range that gets written.
//
// modifies に範囲を書くと、その外側は変わらないことが分かる。配列の一部だけを
// 埋める関数で効く。
// A range in modifies tells the caller that everything outside it is unchanged.
// That is what a function filling part of an array needs.

void fill_prefix(int* p, int n);

// 先頭だけを埋めたあと、末尾の値はそのまま使える。
// After filling the prefix, the value at the end is still known.
int keeps_tail()
{
    int a[8];
    a[7] = 42;
    fill_prefix(a, 4);
    return a[7];
}

// 埋めた範囲の中は、呼び出し前の値を当てにできない。
// Inside the filled range, the value from before the call cannot be relied on.
int forgets_prefix()
{
    int a[8];
    a[0] = 42;
    fill_prefix(a, 4);
    return a[0];
}
