// 矛盾した事前条件。
// A precondition that contradicts itself.
//
// 事前条件を同時に満たす入力が無いと、その関数についてはどんな事後条件でも
// 「破れる入力が無い」ことになる。論理としては正しいが、確かめたことには
// ならない。書き間違いでこの形になると、検査が止まったことに気づかないまま
// ビルドが通ってしまうので、矛盾していることを未検証として報告する。
// When no input satisfies the preconditions at once, there is no input that can
// break any postcondition of that function. That is sound as logic but it
// establishes nothing. A typo landing here would stop the checking without
// anyone noticing while the build stays green, so the contradiction itself is
// reported as a gap.
int never_called(int x)
{
    return 1 / 0;            // 到達しない前提なので、ここは問われない
}

// 条件が両立する形。こちらはふつうに検証される。
// Conditions that can hold together: verified as usual.
int reachable(int x)
{
    return 100 / x;
}
