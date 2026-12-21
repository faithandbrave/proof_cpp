// 二分探索の中点。素直に書くと lo + hi が桁あふれする。
// The midpoint in a binary search. Written naively, lo + hi overflows.
int midpoint_naive(int lo, int hi)
{
    return (lo + hi) / 2;
}

// 桁あふれしない書き方。
// A formulation that does not overflow.
int midpoint_safe(int lo, int hi)
{
    return lo + (hi - lo) / 2;
}
