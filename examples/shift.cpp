// 左シフト。未定義動作になる条件が C++ のバージョンで変わる。
int shift_left(int x, int n)
{
    return x << n;
}
