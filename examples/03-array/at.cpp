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

// 多次元配列。次元ごとに添字を確かめる。平らにした記憶域の端だけを見ると、
// 内側の寸法を越えて隣の行へはみ出すアクセスを見逃す。
// A multidimensional array: each dimension's subscript is checked. Looking only
// at the end of the flattened storage would miss an access that runs past the
// inner extent into the next row.
int cell(int row, int col)
{
    int grid[2][3] = {{1, 2, 3}, {4, 5, 6}};
    return grid[row][col];
}

// 内側の寸法を越えている。平らに見れば記憶域の中だが、`grid[0]` は要素数 3 の
// 配列なので、その外である。
// Past the inner extent: flattened it is still inside the storage, but
// `grid[0]` is an array of three, and this is outside it.
int spills(int row)
{
    int grid[2][3] = {{1, 2, 3}, {4, 5, 6}};
    return grid[row][4];
}

// 行の先頭を指すポインタを受け取る形。行数は呼び出し元が決めるので分からない。
// Taking a pointer to the first row: how many rows there are is the caller's,
// and is not known here.
int from_row(int (*m)[3], int col)
{
    return m[0][col];
}

// 行の中を歩く。要素の値まで追える。
// Walking inside a row: the element values are followed.
int in_row(int k)
{
    int grid[2][3] = {{1, 2, 3}, {4, 5, 6}};
    int* p = &grid[0][0];
    return p[k];
}

// 行をまたいで歩いている。平らに見れば記憶域の中だが、`grid[0]` は要素数 3 の
// 配列なので、その外へ出た時点で未定義動作である（[expr.add]/4）。
// Walking across rows. Flattened it is still inside the storage, but `grid[0]`
// is an array of three, and leaving it is undefined behaviour ([expr.add]/4).
int across_rows(int k)
{
    int grid[2][3] = {{1, 2, 3}, {4, 5, 6}};
    int* p = &grid[0][0];
    return p[k];
}
