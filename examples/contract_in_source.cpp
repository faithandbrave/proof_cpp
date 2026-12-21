// 契約を C++ ソースに直接書く例。
//
// Clang は C++26 の契約プログラミング (P2900R14) を未実装なので、
// include/proof_cpp_contract.h が `pre` / `post` を annotate 属性へ展開する。
// 契約は ClangIR に #cir.annotation<"pre:..."> として残り、検証器が読み取る。
//
// 式は AnTT の記法で解釈される。C++ ソースには ASCII の綴り (<=, &&, !=) を
// 書いておけば、検証器が AnTT の綴り (≤, ×, ≢) へ正規化する。

int clamp_to_positive(int x)
    pre(intMin < x)
    post(r: 0 <= r)
    post(r: cond (0 < x) (r == x) (r == 0))
{
    return x > 0 ? x : 0;
}

int average(int a, int b)
    pre(0 <= a) pre(0 <= b)
    post(r: r == (a + b) / 2)
{
    return a / 2 + b / 2 + (a % 2 + b % 2) / 2;
}
