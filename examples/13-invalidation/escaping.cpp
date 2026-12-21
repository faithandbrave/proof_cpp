// 局所変数のアドレスが、関数より長く残る場所へ渡る経路。
// Paths by which a local's address reaches somewhere that outlives the function.
//
// 関数を抜けた時点で局所変数の寿命は尽きる（[basic.life]/5）。そのアドレスを
// グローバル変数やメンバへ入れておくと、あとからの読み書きは未定義動作になる。
// 返すだけでなく、入れる経路と、呼び出し先に入れさせる経路がある。
// A local's lifetime ends when the function returns ([basic.life]/5). Storing
// its address in a global or a member leaves later reads and writes undefined.
// Besides returning it there is storing it, and having a callee store it.

int* saved;

struct Holder {
    int* kept;
};

Holder shared;

// ---- 返す / Returning ------------------------------------------------------

int* returned()
{
    int x = 0;
    return &x;
}

// ---- 入れる / Storing ------------------------------------------------------

void stashed_in_global()
{
    int x = 0;
    saved = &x;
}

void stashed_in_member()
{
    int x = 0;
    shared.kept = &x;
}

// 局所変数のメンバへ入れるぶんには、寿命は同じなので問題がない。
// Storing it in a local's member is fine: the lifetimes match.
int local_holder()
{
    int x = 0;
    Holder h;
    h.kept = &x;
    return *h.kept;
}

// ---- 呼び出し先に入れさせる / Having a callee store it ---------------------

// この関数自体は正しい。渡されたものを保存するだけである。
// Correct in itself: it only keeps what it was handed.
void keep(int* p)
{
    saved = p;
}

// 局所変数を渡している。keep の本体から「渡されたものを関数より長く生きる
// ところへ入れる」と読み取れるので、呼び出し側で報告できる。
// Hands it a local. The body of keep says it stores what it is given somewhere
// that outlives the call, so the caller can be told.
void stashed_through_call()
{
    int x = 0;
    keep(&x);
}

// 静的記憶域なら、寿命は関数より長い。
// Static storage outlives the function.
void kept_static()
{
    static int x = 0;
    keep(&x);
}
