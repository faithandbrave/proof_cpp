// 単位の取り違え。
// A unit mix-up.
//
// 型では区別できない誤りの代表である。秒とミリ秒はどちらも `int` なので、
// コンパイラは取り違えを何も言わない。事後条件と、呼び出し先の事前条件に書いた
// 範囲が、その取り違えを捉える。
// This is the classic error a type cannot catch: seconds and milliseconds are
// both `int`, so the compiler says nothing. A postcondition, and the range in
// the callee's precondition, catch it.

// 秒をミリ秒に直す。
// Converts seconds to milliseconds.
int to_milliseconds(int seconds)
{
    return seconds * 1000;
}

// 1000 倍を忘れている。型は合うが、単位が合わない。
// Forgets the factor of 1000. The types agree; the units do not.
int to_milliseconds_broken(int seconds)
{
    return seconds;
}

// 本体はここに無い。契約だけを信頼の置きどころとして置く。
// The body is elsewhere; the contract alone is where trust is placed.
int wait_for(int timeout_ms);

// ミリ秒に直してから渡している。
// Converts to milliseconds before handing it over.
int wait_seconds(int seconds)
{
    return wait_for(to_milliseconds(seconds));
}

// 秒のまま渡している。`wait_for` が待つのは 1 秒ではなく 2 ミリ秒になる。
// Hands over seconds. `wait_for` would wait 2 milliseconds, not 2 seconds.
int wait_seconds_broken(int seconds)
{
    return wait_for(seconds);
}
