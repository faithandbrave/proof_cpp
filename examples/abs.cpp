// 絶対値。x == INT_MIN のとき -x は int で表現できない。
int my_abs(int x)
{
    if (x < 0) {
        return -x;
    }
    return x;
}
