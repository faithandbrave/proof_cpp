// ループが止まることの証明。
// Proving that a loop terminates.
//
// decreases に測度を書くと、反復ごとに真に減ること、0 を下回らないことの2つが
// 証明義務になる。両方が成り立てば、そのループは必ず止まる。
// A measure written in decreases turns into two obligations: that it strictly
// decreases on each iteration, and that it never goes below zero. Both holding
// means the loop always terminates.

// 素直な数え上げ。n - i が毎回 1 ずつ減る。
// A straightforward count. n - i falls by one each time.
int count_up(int n)
{
    int c = 0;
    for (int i = 0; i < n; ++i) {
        c = c + 1;
    }
    return c;
}

// i を増やし忘れている。測度が減らない。
// Forgets to advance i, so the measure does not decrease.
int forgot_to_advance(int n)
{
    int c = 0;
    for (int i = 0; i < n; ) {
        c = c + 1;
    }
    return c;
}

// 2 ずつ引くので、n が奇数だと 0 を跨いで止まらない。
// Subtracting two at a time steps over zero when n is odd.
int countdown_by_two(int n)
{
    while (n != 0) {
        n = n - 2;
    }
    return n;
}
