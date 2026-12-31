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

// 3つのポインタ引数。分け方は「すべて別々」から「すべて同じ」まで5通りある。
// `a` と `b` が同じなら、`*a` には `t`（もとの `*a`）ではなく `*c` が残る。
// Three pointer parameters: there are five ways to partition them, from all
// distinct to all the same. When `a` and `b` are the same, what is left in
// `*a` is `*c`, not `t` (the original `*a`).
void rotate_three(int* a, int* b, int* c)
{
    int t = *a;
    *a = *b;
    *b = *c;
    *c = t;
}

// 互いに別名でないことを事前条件にすれば、同じ本体でも証明できる。
// Requiring that no two of them alias proves the same body.
void rotate_distinct(int* a, int* b, int* c)
{
    int t = *a;
    *a = *b;
    *b = *c;
    *c = t;
}
