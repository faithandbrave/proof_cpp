// 再帰が有限で終わることの証明。
// Proving that a recursion bottoms out.
//
// 自分自身を呼ぶところで、decreases に書いた測度が減ることを確かめる。ループと
// 同じ考え方で、再帰の深さが有限であることが言える。
// At the self-call, the measure written in decreases is checked to fall. The
// same reasoning as for loops shows that the recursion has finite depth.

// 10 進表記の各桁を足す。n / 10 は n より小さくなる。
// Adds the decimal digits. n / 10 is smaller than n.
int digit_sum(int n)
{
    if (n == 0) {
        return 0;
    }
    return n % 10 + digit_sum(n / 10);
}

// 引数を減らし忘れている。測度が減らない。
// Forgets to reduce the argument, so the measure does not fall.
int no_progress(int n)
{
    if (n <= 1) {
        return 1;
    }
    return no_progress(n);
}

// 2 ずつ減らすので、奇数から始めると 0 を跨ぐ。
// Reducing by two steps over zero when starting from an odd number.
int even_only(int n)
{
    if (n == 0) {
        return 0;
    }
    return even_only(n - 2);
}
