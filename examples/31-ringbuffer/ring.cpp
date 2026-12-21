// 固定長のリングバッファ。
// A fixed-capacity ring buffer.
//
// 巻き戻しを剰余で書く形は実務でよく出るし、巻き戻しを忘れる誤りもよく出る。
// 型の不変条件に「書き込み位置は容量の中」と書いておけば、忘れたほうが領域の外へ
// 書くことが分かる。
// Wrapping with a remainder is a common shape, and so is forgetting to wrap. A
// type invariant saying the write position stays inside the capacity shows that
// the version which forgets writes past the region.

struct Ring {
    int* data;
    int cap;
    int head;
    int len;
};

int ring_size(const Ring* r)
{
    return r->len;
}

bool ring_full(const Ring* r)
{
    return r->len == r->cap;
}

// 巻き戻してから書く。
// Wraps, then writes.
void ring_push(Ring* r, int value)
{
    int at = r->head + r->len;
    if (at >= r->cap) {
        at = at - r->cap;
    }
    r->data[at] = value;
    r->len = r->len + 1;
}

// 巻き戻しを忘れている。head + len が容量を越えると領域の外へ書く。
// Forgets to wrap: once head + len passes the capacity, it writes past the
// region.
void ring_push_broken(Ring* r, int value)
{
    int at = r->head + r->len;
    r->data[at] = value;
    r->len = r->len + 1;
}
