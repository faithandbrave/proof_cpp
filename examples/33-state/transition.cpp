// 状態機械。
// A state machine.
//
// 取りうる状態を事前条件で囲い、遷移の結果もその中に収まること、終端状態から
// 出ないことを事後条件で述べる。`default` を書き忘れた遷移は、囲いの外の値を
// 返す。
// The reachable states are fenced by a precondition; the postcondition says
// every transition lands inside the fence and never leaves the terminal state.
// A transition that forgets its default returns a value outside it.
enum State { Idle = 0, Running = 1, Paused = 2, Done = 3 };

// 入力に応じて次の状態へ移る。どの経路も囲いの中に収まる。
// Moves to the next state. Every path stays inside the fence.
int step(int s, int event)
{
    if (s == Done) {
        return Done;
    }
    if (event == 0) {
        return Idle;
    }
    if (event == 1) {
        return Running;
    }
    if (event == 2) {
        return Paused;
    }
    return Done;
}

// 当てはまる入力が無いとき、入力そのものを返してしまう。囲いの外へ出る。
// Returns the event itself when nothing matches, which leaves the fence.
int step_broken(int s, int event)
{
    if (s == Done) {
        return Done;
    }
    if (event == 1) {
        return Running;
    }
    return event;
}
