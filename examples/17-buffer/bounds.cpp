// ポインタで渡された領域の境界。
// The bounds of a region passed as a pointer.
//
// 配列と違って、ポインタには大きさの情報がない。契約に `size p` と書いて宣言すれば、
// 添字がその範囲に収まることを検査できる。
// Unlike an array, a pointer carries no size. Declaring `size p` in the contract
// is what lets the subscript be checked against it.

// 添字を確かめずに読んでいる。
// Reads without checking the subscript.
int unchecked(const int* a, int n, int i)
{
    return a[i];
}

// 添字が範囲に収まることを事前条件にしてある。
// The subscript is required to be in range.
int checked(const int* a, int n, int i)
{
    return a[i];
}

// 境界をひとつ越えて書いている。
// Writes one element past the end.
void fill_off_by_one(int* dst, int n)
{
    for (int k = 0; k <= n; ++k) {
        dst[k] = 0;
    }
}

// 正しい範囲を埋めている。
// Fills the correct range.
void fill(int* dst, int n)
{
    for (int k = 0; k < n; ++k) {
        dst[k] = 0;
    }
}
