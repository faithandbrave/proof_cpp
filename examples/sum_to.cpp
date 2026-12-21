// 0 から n-1 までの総和。
int sum_to(int n)
{
    int s = 0;
    for (int i = 0; i < n; ++i) {
        s += i;
    }
    return s;
}
