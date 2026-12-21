// 外部から来た値の扱い。
//
// read_int / read_byte は本体が無いので、戻り値は型が許すどんな値にもなりうる
// ものとして扱われる。入力そのものには何も仮定できないため、「受け取った値を
// 検証してから使っている」ことのほうを証明する。

int read_int();
unsigned char read_byte();

// 「0 から 100 を返す」と文書化されている外部 API。
int read_percent();

int scale(int percent, int value)
    pre(0 <= percent) pre(percent <= 100)
    pre(0 <= value) pre(value <= 1000000)
    post(r: 0 <= r && r <= value)
{
    return value * percent / 100;
}

// 検証せずに外部入力をそのまま渡す。
int apply_unchecked(int value)
{
    int percent = read_int();
    return scale(percent, value);
}

// 受け取った値を有効な範囲へ丸めてから渡す。
int apply_checked(int value)
{
    int percent = read_int();
    if (percent < 0) {
        percent = 0;
    }
    if (percent > 100) {
        percent = 100;
    }
    return scale(percent, value);
}

// 外部入力を配列の添字に使う。マスクにより範囲内に収まる。
int pick_masked()
{
    int a[4];
    a[0] = 10;
    a[1] = 20;
    a[2] = 30;
    a[3] = 40;
    return a[read_byte() & 3];
}

// マスクを忘れると範囲外になりうる。
int pick_raw()
{
    int a[4];
    a[0] = 10;
    a[1] = 20;
    a[2] = 30;
    a[3] = 40;
    return a[read_byte()];
}

// 外部 API の保証を信頼して、検証を省く。
int apply_trusted(int value)
{
    return scale(read_percent(), value);
}
