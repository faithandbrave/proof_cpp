// 絶対値。x が INT_MIN のとき -x は int で表現できない。
// Absolute value. For x == INT_MIN, -x is not representable as an int.
int my_abs(int x)
{
    if (x < 0) {
        return -x;
    }
    return x;
}
