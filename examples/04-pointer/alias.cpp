// 2つのポインタ引数が同じオブジェクトを指す場合。
// When two pointer parameters point at the same object.
//
// 呼び出し元は `f(&x, &x)` と書ける。別名を考えずに検証すると、`p` と `q` が
// 別のものだという前提で証明してしまう。
// A caller may write `f(&x, &x)`. Verifying without considering aliasing would
// prove things on the assumption that p and q are distinct.
int write_then_divide(int* p, int* q)
{
    *p = 1;
    *q = 0;
    return 100 / *p;
}

// 比較の結果で分かれる経路も、別名のときだけ通る。
// The path taken on the comparison is reached only when they alias.
int compare(int* p, int* q)
{
    if (p == q) {
        return 1 / 0;
    }
    return 0;
}

// 別名でないことを事前条件にすれば、同じ本体でも証明できる。
// Requiring that they do not alias proves the same body.
int distinct(int* p, int* q)
{
    *p = 1;
    *q = 0;
    return 100 / *p;
}
