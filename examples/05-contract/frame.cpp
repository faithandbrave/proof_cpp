// 呼び出し先が何を書き換えるか（フレーム条件）。
// What a callee may modify: the frame condition.
//
// modifies に挙げた記憶域だけが書き換わる。挙がっていないものは変わらないので、
// 呼び出し元が持っていた知識をそのまま使い続けられる。
// Only the storage listed in modifies may change. Anything else stays as it was,
// so the caller keeps what it already knew.

void set_to(int* p, int v);
void clear_both(int* p, int* q);

// 書き換えた側は、事後条件どおりの値になる。
// The one that was written takes the value the postcondition states.
int use_written()
{
    int x = 0;
    set_to(&x, 42);
    return x;
}

// 書き換えていない側は、呼び出し前の値のまま。
// The one that was not written keeps its value from before the call.
int use_untouched()
{
    int x = 1;
    int y = 2;
    set_to(&x, 42);
    return y;
}

// 両方を書き換える関数のあとでは、どちらの値も当てにできない。
// After a function that writes both, neither value can be relied on.
int use_after_clear()
{
    int x = 1;
    int y = 2;
    clear_both(&x, &y);
    return x + y;
}

// 宣言どおり *p だけを書き換える。
// Writes only *p, as declared.
void write_one(int* p, int* q)
{
    *p = 1;
}

// q も書き換えているのに、modifies に挙げていない。
// Writes q as well, without listing it in modifies.
void write_both(int* p, int* q)
{
    *p = 1;
    *q = 2;
}
