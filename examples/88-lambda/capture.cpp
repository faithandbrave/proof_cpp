// ラムダの扱い。効果は読めるが、戻り値は読まない。
// Lambdas: the effect is read from the body, the return value is not.
#include <vector>

// 証明できる: ラムダの戻り値に頼らない。
// Proved: the return value of the lambda is not relied upon.
int ignores_result(int y)
{
    auto f = [](int a) { return a + 1; };
    f(y);   // 呼ぶだけ / called, result unused
    return y;
}

// 証明できる: ラムダを使わず、名前の付いた関数に出した形。
// Proved: the work is in a named function instead.
int add_one(int a) { return a + 1; }
int uses_named(int y) { return add_one(y); }

// 証明できる: ラムダ自身に契約を書いたので、戻り値が使える。
// Proved: a contract is written on the lambda, so its return value is usable.
int uses_result(int y)
{
    auto f = [](int a) { return a + 1; };
    return f(y);
}

// 証明できる: 捕捉した値は、閉包のメンバとして名指しできる。
// Proved: a captured value is named through the closure.
int uses_capture(int x)
{
    auto add = [x](int y) { return x + y; };
    return add(1);
}

// 証明できる: ラムダが書き換えた場所は読める（効果だけは追う）。
// Proved: where the lambda wrote is read (the effect is tracked).
void writes_through(int* p)
{
    auto store = [](int* q) { *q = 0; };
    store(p);
}

// 証明できない: 契約を書いていないラムダの戻り値に頼る。手がかりが出る。
// Not proved: relies on the return value of a lambda with no contract.
int no_contract(int y)
{
    auto f = [](int a) { return a * 2; };
    return f(y);
}
