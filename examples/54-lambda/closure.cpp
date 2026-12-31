// ラムダに契約を書く。
// Writing a contract for a lambda.
//
// ラムダの呼び出しも、契約の無い関数の呼び出しと同じ扱いになる。本体から推論
// するのは効果だけで、事後条件は推論しない（[契約の無い関数をまたぐとき]）。
// したがって、戻り値について言いたければラムダにも契約を書く。
// A call to a lambda is handled like a call to any function with no contract:
// only effects are inferred from a body, never postconditions. So to say
// anything about what it returned, the lambda needs a contract too.
//
// ラムダは名前を持たないので、マングル名で指す。`--all` で走らせると、その名前
// が関数の見出しに出る。閉包が第 1 引数なので、仕様でもそう宣言する。
// A lambda has no name, so it is named by its mangled symbol, which `--all`
// prints as the function heading. The closure is the first argument, and the
// specification declares it that way.
//
//   .venv/bin/python -m cirproof examples/54-lambda/closure.cpp --std c++23

int apply_identity(int x) noexcept
{
    auto f = [](int a) { return a; };
    return f(x);
}

int apply_capture(int x) noexcept
{
    auto f = [x]() { return x; };
    return f();
}
