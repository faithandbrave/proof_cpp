// 呼び出し先がグローバル変数に触るかどうか。
// Whether a callee touches a global variable.
//
// 契約の無い関数は、何を書き換えたか分からない。呼び出しのあとは、グローバル変数
// について知っていたことを捨てる。契約のある関数なら、modifies に挙がっていない
// ものは変わらないと分かる。
// Nothing is known about what a function without a contract wrote, so knowledge
// about global variables is dropped after the call. With a contract, anything
// not listed in modifies is unchanged.

int counter;

void bump();            // 契約なし / no contract
void touch_nothing();   // 契約あり、modifies なし / a contract that lists no writes
void bump_counter();    // 契約あり、counter を 1 増やす / adds one to counter

// 呼び出し先が counter を書き換えたかもしれない。
// The callee may have written counter.
int after_unknown()
{
    counter = 0;
    bump();
    return counter;
}

// 何も書き換えないと宣言しているので、0 のまま。
// Declared to write nothing, so it is still 0.
int after_pure()
{
    counter = 0;
    touch_nothing();
    return counter;
}

// 1 増やすと宣言しているので、1 になる。
// Declared to add one, so it becomes 1.
int after_bump()
{
    counter = 0;
    bump_counter();
    return counter;
}
