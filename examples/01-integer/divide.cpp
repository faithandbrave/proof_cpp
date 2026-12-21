// 整数除算。0 による除算と INT_MIN / -1 が未定義動作になる。
// Integer division. Division by zero and INT_MIN / -1 are undefined behaviour.
int divide(int a, int b)
{
    return a / b;
}
