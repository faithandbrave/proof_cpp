// 相互再帰の停止性。
//
// 自分自身を呼ぶ再帰の停止性は、入口の測度と呼び出し時の測度を比べて証明できる。
// 2 つの関数が互いを呼ぶ形は、どちらの関数を見ても自分自身の呼び出しが無いので、
// 測度を比べる場所が無い。
//
// この検証器は、そこを「止まる」とは言わない（判定は部分正当性にとどまる）。
// ただし長いあいだ、`decreases` を書いたこと自体には何も言わなかった。書いた側は
// 停止性を証明したつもりになる。いまは、測度を見る場所が無いことを報告する。
//
// Termination of mutual recursion.
//
// For a function that calls itself, termination is proved by comparing the
// measure at the way in with the measure at the call. Where two functions call
// each other, neither has a call to itself, so there is nowhere to compare.
//
// This verifier does not call that terminating (the verdict stays at partial
// correctness). For a long time, though, it said nothing about the `decreases`
// having been written, leaving the writer believing termination was proved. It
// now reports that there is nowhere to look at the measure.
//
//   .venv/bin/python -m cirproof examples/71-mutual/recursion.cpp --std c++17

int odd_step(int n);

// 自分自身を呼ぶ。測度が減ることを確かめられるので、全正当性が出る。
// Calls itself: the measure can be shown to decrease, so total correctness comes
// out.
int down_alone(int n)
{
    if (n <= 0) {
        return 0;
    }
    return down_alone(n - 1);
}

// 互いを呼ぶ。測度を見る場所が無いことが報告される。
// Call each other: that there is nowhere to look at the measure is reported.
int even_step(int n)
{
    if (n <= 0) {
        return 0;
    }
    return odd_step(n - 1);
}

int odd_step(int n)
{
    if (n <= 0) {
        return 1;
    }
    return even_step(n - 1);
}
