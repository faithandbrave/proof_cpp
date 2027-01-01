// 未定義動作のパターン集。
// A catalogue of undefined behaviour.
//
// 契約を書かずに、未定義動作の検査だけを行う。
// Checked for undefined behaviour alone, with no contracts.
//
//   ./verify examples/12-undefined/patterns.cpp --all

#include <mutex>

// --- 整数演算 / Integer arithmetic -----------------------------------------

// 符号付き整数のオーバーフロー。
// Signed integer overflow.
int signed_overflow(int a, int b)
{
    return a + b;
}

// 符号なしは法 2^N で定義された動作なので、検証条件は出ない。
// Unsigned wraparound is defined behaviour, so no condition is generated.
unsigned unsigned_wraps(unsigned a, unsigned b)
{
    return a + b;
}

// 0 による除算。
// Division by zero.
int divide_by_zero(int a, int b)
{
    return a / b;
}

// INT_MIN / -1 は int で表現できない。
// INT_MIN / -1 is not representable as an int.
int divide_overflow(int a, int b)
{
    return a / b;
}

// 単項マイナスも INT_MIN でオーバーフローする。
// Unary minus overflows at INT_MIN too.
int negate(int x)
{
    return -x;
}

// シフト量が型の幅以上、または負。
// A shift amount at or beyond the width of the type, or negative.
int shift_amount(int x, int n)
{
    return x << n;
}

// --- 記憶域の読み書き / Reading and writing storage -------------------------

// 不定値の読み出し。C++26 ではエラー性動作に格下げされた。
// Reading an indeterminate value. In C++26 this became erroneous behaviour.
int uninitialized()
{
    int x;
    return x;
}

// 配列の範囲外。負の添字も符号なしの比較で弾かれる。
// Out of bounds. A negative subscript is caught by the unsigned comparison too.
int out_of_bounds(int i)
{
    int a[4];
    a[0] = 0;
    a[1] = 1;
    a[2] = 2;
    a[3] = 3;
    return a[i];
}

// 配列の末尾のひとつ先までしかポインタを作れない。
// A pointer may be formed only up to one past the end of the array.
int* past_the_end()
{
    static int a[4];
    return a + 5;
}

// --- ポインタと寿命 / Pointers and lifetime --------------------------------

// null ポインタの参照外し。
// Dereferencing a null pointer.
int deref_null()
{
    int* p = nullptr;
    return *p;
}

// 呼び出し元では x の寿命が尽きている。
// By the time the caller sees it, the lifetime of x has ended.
int* return_local()
{
    int x = 1;
    return &x;
}

// スコープを抜けたあとのアクセス。
// Access after the scope has ended.
int use_after_scope()
{
    int* p = nullptr;
    {
        int y = 1;
        p = &y;
    }
    return *p;
}

// --- 動的記憶域 / Dynamic storage ------------------------------------------

// 解放したあとのアクセス。
// Access after the release.
int use_after_free()
{
    int* p = new int(1);
    delete p;
    return *p;
}

// 二度解放している。
// Released twice.
void double_free()
{
    int* p = new int(1);
    delete p;
    delete p;
}

// new[] で確保して delete で解放している。
// Acquired with new[] and released with delete.
void mismatched_delete()
{
    int* p = new int[4];
    delete p;
}

// --- 制御フロー / Control flow ---------------------------------------------

// 値を返さずに関数の終わりに達する経路がある。
// One path reaches the end of the function without returning a value.
int missing_return(int x)
{
    if (x > 0) {
        return 1;
    }
}

// --- 止まったときの報告 / Reporting when the run stops ------------------------

// 検証器が読めない形に当たると、その関数はそこで止まる。止まるまでに見つかって
// いた未定義動作は、捨てずに出す。そこまでの経路は実際に実行しているので、
// 反例は本物である。ここでは null の mutex に対する try_lock が先に捕まり、
// そのあと unlock の資源の指定が読めずに止まる。
// When the verifier meets a form it cannot read, that function stops there, and
// the undefined behaviour found before the stop is printed rather than
// discarded: the paths reaching it were executed, so the counterexample is real.
// Here the try_lock on a null mutex is caught first, and the run then stops on
// the unlock, whose resource cannot be resolved.
bool lock_through_null()
{
    std::mutex* m = nullptr;
    if (m->try_lock()) {
        m->unlock();
        return true;
    }
    return false;
}
