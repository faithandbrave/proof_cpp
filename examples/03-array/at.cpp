// 配列の添字アクセス。
// Array subscripting.
int at(int i)
{
    int a[4];
    a[0] = 10;
    a[1] = 20;
    a[2] = 30;
    a[3] = 40;
    return a[i];
}

// 集成体初期化。定数をまとめて写す形になるので、各要素の値も追える。
// Aggregate initialisation: the constants are copied in as a block, and the
// value of each element is followed.
int initialised(int i)
{
    int a[4] = {10, 20, 30, 40};
    return a[i];
}
