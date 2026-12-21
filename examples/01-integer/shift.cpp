// 左シフト。未定義動作になる条件が C++ のバージョンで変わる。
// Left shift. Which cases are undefined behaviour depends on the C++ version.
int shift_left(int x, int n)
{
    return x << n;
}
