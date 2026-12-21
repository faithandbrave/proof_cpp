// 契約を C++ ソースに直接書く例。
//
// Clang は C++26 の契約プログラミング (P2900R14) を未実装なので、
// include/proof_cpp_contract.h が `pre` / `post` を annotate 属性へ展開する。
// 契約は ClangIR に #cir.annotation<"pre:..."> として残り、検証器が読み取る。

int clamp_to_positive(int x)
    pre(x > INT_MIN)
    post(r: r >= 0)
    post(r: x > 0 ? r == x : r == 0)
{
    return x > 0 ? x : 0;
}

int average(int a, int b)
    pre(a >= 0) pre(b >= 0)
    post(r: r == (a + b) / 2)
{
    return a / 2 + b / 2 + (a % 2 + b % 2) / 2;
}
