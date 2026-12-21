// switch 文。
// The switch statement.
//
// case ごとに経路を分け、break が無ければ次の case へ続く（フォールスルー）。
// どの case にも当たらない経路も、default が無ければ残る。
// Each case is a path of its own, and without a break the next case follows.
// The path where no case matches remains unless there is a default.

// default があるので、r は必ず 0 以外になる。
// With a default, r is never left at zero.
int with_default(int x)
{
    int r = 0;
    switch (x) {
        case 1: r = 10; break;
        case 2:
        case 3: r = 20; break;
        default: r = 30; break;
    }
    return 100 / r;
}

// default が無いので、どの case にも当たらない経路で r が 0 のまま残る。
// Without a default, the path where nothing matches leaves r at zero.
int without_default(int x)
{
    int r = 0;
    switch (x) {
        case 1: r = 10; break;
        case 2: r = 20; break;
    }
    return 100 / r;
}

// break が無いので case 1 から case 2 へ続く。
// No break, so case 1 continues into case 2.
int falls_through(int x)
{
    int r = 0;
    switch (x) {
        case 1: r = 1;
        case 2: r = r + 2; break;
    }
    return r;
}
