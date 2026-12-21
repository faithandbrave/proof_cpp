// 二分探索。
// A binary search.
//
// 範囲外を読まないこと、必ず止まること、戻り値が有効な添字か -1 であることを、
// 不変条件と測度と事後条件で分けて述べる。中点の求め方を素朴に書くと桁あふれする
// ので、差の半分で求める。
// That it reads nothing out of range, always terminates, and returns either a
// valid index or -1, stated as an invariant, a measure and a postcondition. The
// naive midpoint overflows, so it is computed from half the difference.
int binary_search(const int* a, int n, int key)
{
    int lo = 0;
    int hi = n;
    int mid = 0;
    while (lo < hi) {
        mid = lo + (hi - lo) / 2;
        if (a[mid] == key) {
            return mid;
        }
        if (a[mid] < key) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return -1;
}

// 上側を含めてしまっている。`hi = mid` のかわりに `hi = mid - 1` と書くべき形を
// `lo = mid` にすると、`lo` が動かず止まらなくなる。
// Keeps the upper half: writing `lo = mid` where the shape calls for moving
// past the midpoint leaves `lo` where it was, and the loop does not finish.
int binary_search_stuck(const int* a, int n, int key)
{
    int lo = 0;
    int hi = n;
    int mid = 0;
    while (lo < hi) {
        mid = lo + (hi - lo) / 2;
        if (a[mid] == key) {
            return mid;
        }
        if (a[mid] < key) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return -1;
}
