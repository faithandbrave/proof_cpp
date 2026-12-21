// 契約を C++ ソースに直接書く例。
// Contracts written directly in the C++ source.
//
// Clang は C++26 の契約プログラミング (P2900R14) を未実装なので、
// include/proof_cpp_contract.h が pre / post を annotate 属性へ展開する。
// 契約は ClangIR に #cir.annotation<"pre:..."> として残り、検証器が読み取る。
// Clang does not implement C++26 contracts (P2900R14), so
// include/proof_cpp_contract.h expands pre / post into annotate attributes.
// They survive into ClangIR as #cir.annotation<"pre:...">, where the verifier
// reads them.
//
// 式は AnTT の記法で解釈される。C++ ソースには ASCII の綴り (<=, &&, !=) を
// 書いておけば、検証器が AnTT の綴り (≤, ×, ≢) へ正規化する。
// Expressions are read in AnTT's notation. Writing the ASCII spellings (<=, &&,
// !=) in the C++ source is enough; the verifier normalises them.

int clamp_to_positive(int x)
    pre(intMin < x)
    post(r: 0 <= r)
    post(r: cond (0 < x) (r == x) (r == 0))
{
    return x > 0 ? x : 0;
}

// 桁あふれを避ける平均の実装が、数学的な (a + b) / 2 と一致することを証明する。
// Proves that this overflow-avoiding average agrees with the mathematical
// (a + b) / 2.
int average(int a, int b)
    pre(0 <= a) pre(0 <= b)
    post(r: r == (a + b) / 2)
{
    return a / 2 + b / 2 + (a % 2 + b % 2) / 2;
}
